/**
 * DN Associates — review-to-Sheet webhook (Google Apps Script).
 *
 * SETUP (one time):
 *   1. Open the target Google Sheet (the one the admin watches).
 *   2. Extensions -> Apps Script. Delete any code, paste THIS file, Save.
 *   3. Deploy -> New deployment -> type "Web app".
 *        - Execute as: Me
 *        - Who has access: Anyone
 *      -> Deploy -> Authorize -> copy the Web app URL (ends in /exec).
 *   4. On the review box, set that URL as DN_SHEET_WEBHOOK (the deploy script
 *      reads it), then restart dn-review.
 *
 * Each verdict the reviewers submit appends one row to a "Reviews" tab:
 *   timestamp | user | type | file | number | in_DN_Docs | verdict
 */
function doPost(e) {
  var lock = LockService.getScriptLock();
  lock.waitLock(30000); // serialize appends so concurrent reviewers don't clash
  try {
    var d = JSON.parse(e.postData.contents);
    var rows = d.rows || [d];           // accept a batch {rows:[...]} or a single row
    var kind = d.kind || 'review';      // 'review' -> Reviews tab, 'upload' -> Uploads tab
    var ss = SpreadsheetApp.getActiveSpreadsheet();
    var now = new Date();
    var values, sh;
    if (kind === 'upload') {
      sh = ss.getSheetByName('Uploads') || ss.insertSheet('Uploads');
      if (sh.getLastRow() === 0) sh.appendRow(['timestamp', 'user', 'type', 'file', 'status']);
      values = rows.map(function (r) {
        return [now, r.user || '', r.type || '', r.file || '', r.status || 'pending OCR'];
      });
    } else {
      sh = ss.getSheetByName('Reviews') || ss.insertSheet('Reviews');
      if (sh.getLastRow() === 0) sh.appendRow(['timestamp', 'user', 'type', 'file', 'number', 'in_DN_Docs', 'verdict']);
      values = rows.map(function (r) {
        return [now, r.user || '', r.type || '', r.file || '', r.number || '', r.in_db || '', r.verdict || ''];
      });
    }
    if (values.length) {
      sh.getRange(sh.getLastRow() + 1, 1, values.length, values[0].length).setValues(values);
    }
    return ContentService
      .createTextOutput(JSON.stringify({ ok: true, appended: values.length }))
      .setMimeType(ContentService.MimeType.JSON);
  } catch (err) {
    return ContentService
      .createTextOutput(JSON.stringify({ ok: false, error: String(err) }))
      .setMimeType(ContentService.MimeType.JSON);
  } finally {
    lock.releaseLock();
  }
}
