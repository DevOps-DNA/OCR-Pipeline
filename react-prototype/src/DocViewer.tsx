import { useCallback, useEffect, useRef, useState } from "react";

const LENS = 230; // diameter of the glass, px
const MIN_ZOOM = 1.2;
const MAX_ZOOM = 6;
const clampZoom = (z: number) => Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, +z.toFixed(1)));

/**
 * Document viewer that fits ANY document type in one box: fit-to-width with
 * vertical scroll (1-page JPG, landscape scan, or a 6-page stacked PDF all read
 * at a usable size). A real magnifying glass — chrome rim + slim diagonal blue
 * handle + glass glare — follows the cursor (position:fixed so it tracks while
 * scrolled) and fades out smoothly when the cursor leaves the frame.
 *
 * Zoom: the −/+ controls live at the TOP so the loupe never covers them, and
 * CTRL/⌘ + scroll zooms in place while inspecting. Zooming exposes the real JPEG
 * pixels so the reviewer can judge whether the scan is too degraded to trust.
 */
export function DocViewer({ url, filename }: { url: string; filename: string }) {
  const boxRef = useRef<HTMLDivElement>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const lastPos = useRef<{ x: number; y: number } | null>(null);
  const [on, setOn] = useState(false);
  const [zoom, setZoom] = useState(1.5);
  const [lens, setLens] = useState({ visible: false, cx: 0, cy: 0, bgX: 0, bgY: 0, bgW: 0, bgH: 0 });

  // Recompute the magnified crop for a given cursor position + zoom.
  const compute = useCallback((clientX: number, clientY: number, z: number) => {
    const img = imgRef.current;
    if (!img) return;
    const ir = img.getBoundingClientRect();
    const x = clientX - ir.left;
    const y = clientY - ir.top;
    if (x < 0 || y < 0 || x > ir.width || y > ir.height) {
      setLens((l) => (l.visible ? { ...l, visible: false } : l));
      return;
    }
    setLens({
      visible: true,
      cx: clientX,
      cy: clientY,
      bgW: ir.width * z,
      bgH: ir.height * z,
      bgX: -(x * z - LENS / 2),
      bgY: -(y * z - LENS / 2),
    });
  }, []);

  const onMove = useCallback(
    (e: React.MouseEvent) => {
      lastPos.current = { x: e.clientX, y: e.clientY };
      compute(e.clientX, e.clientY, zoom);
    },
    [compute, zoom]
  );

  // CTRL/⌘ + wheel = zoom in place. Native non-passive listener so preventDefault
  // actually stops the browser's page-zoom. Plain wheel still scrolls the doc.
  useEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    const h = (e: WheelEvent) => {
      if (!on || !(e.ctrlKey || e.metaKey)) return;
      e.preventDefault();
      setZoom((prev) => {
        const nz = clampZoom(prev + (e.deltaY < 0 ? 0.3 : -0.3));
        if (lastPos.current) compute(lastPos.current.x, lastPos.current.y, nz);
        return nz;
      });
    };
    el.addEventListener("wheel", h, { passive: false });
    return () => el.removeEventListener("wheel", h);
  }, [on, compute]);

  const step = (d: number) =>
    setZoom((z) => {
      const nz = clampZoom(z + d);
      if (lastPos.current) compute(lastPos.current.x, lastPos.current.y, nz);
      return nz;
    });

  return (
    <div className="h-full w-full flex flex-col min-h-0">
      {/* controls on TOP — always reachable, never under the loupe */}
      <div className="shrink-0 flex items-center justify-between pb-3 text-xs">
        <button
          onClick={() => setOn((o) => !o)}
          className={`px-3 py-1 border tracking-widest ${
            on ? "bg-clinical border-clinical text-white" : "border-white/20 text-white/60 hover:text-white"
          }`}
        >
          {on ? "MAGNIFIER ON" : "MAGNIFIER OFF"}
        </button>
        <div className="flex items-center gap-2 text-white/50">
          {on && <span className="mr-1 text-[10px] tracking-widest text-white/25">CTRL+SCROLL</span>}
          <button onClick={() => step(-0.3)} className="px-2 py-1 border border-white/20 hover:text-white disabled:opacity-30" disabled={!on}>
            −
          </button>
          <span className="w-12 text-center tabular-nums">{zoom.toFixed(1)}×</span>
          <button onClick={() => step(0.3)} className="px-2 py-1 border border-white/20 hover:text-white disabled:opacity-30" disabled={!on}>
            +
          </button>
        </div>
      </div>

      <div
        ref={boxRef}
        onMouseMove={on ? onMove : undefined}
        onMouseLeave={() => setLens((l) => ({ ...l, visible: false }))}
        className={`relative flex-1 min-h-0 border border-white/20 bg-neutral-900 overflow-y-auto overflow-x-hidden ${
          on ? "cursor-none" : ""
        }`}
      >
        <img ref={imgRef} src={url} alt={filename} draggable={false} className="block w-full h-auto" />
      </div>

      {/* the magnifying glass — mounted while ON so it can fade in/out */}
      {on && (
        <div
          className="pointer-events-none fixed z-50"
          style={{
            left: lens.cx - LENS / 2,
            top: lens.cy - LENS / 2,
            width: LENS,
            height: LENS,
            opacity: lens.visible ? 1 : 0,
            transform: lens.visible ? "scale(1)" : "scale(0.9)",
            transition: "opacity 200ms ease, transform 200ms ease",
            willChange: "opacity, transform",
          }}
        >
          {/* handle: anchored just inside the lower-left rim and rotated to lie
              ALONG the radius (≈26°), so it reads as one piece with the ring
              instead of kinking off it. Silver collar → blue shaft, like a real
              loupe. transformOrigin top-center keeps the anchor under the rim. */}
          <div
            style={{
              position: "absolute",
              left: LENS * 0.27,
              top: LENS * 0.86,
              width: 14,
              height: 86,
              borderRadius: 9999,
              background:
                "linear-gradient(180deg,#cfd4d8 0%,#aeb4ba 13%,#5b9bf5 30%,#1d4ed8 100%)",
              transform: "rotate(26deg)",
              transformOrigin: "top center",
              boxShadow: "0 2px 5px rgba(0,0,0,0.5)",
            }}
          />
          {/* chrome rim */}
          <div
            style={{
              position: "absolute",
              inset: 0,
              borderRadius: "50%",
              padding: 6,
              background: "conic-gradient(from 130deg,#ededed,#9aa0a6,#fafafa,#82888e,#ededed)",
              boxShadow: "0 8px 22px rgba(0,0,0,0.5)",
            }}
          >
            {/* the glass: magnified, brightened crop */}
            <div
              style={{
                position: "relative",
                width: "100%",
                height: "100%",
                borderRadius: "50%",
                backgroundImage: `url(${url})`,
                backgroundRepeat: "no-repeat",
                backgroundSize: `${lens.bgW}px ${lens.bgH}px`,
                backgroundPosition: `${lens.bgX}px ${lens.bgY}px`,
                filter: "brightness(1.28) contrast(1.1)",
                boxShadow: "inset 0 0 0 2px rgba(37,99,235,0.4), inset 0 0 22px rgba(0,0,0,0.35)",
              }}
            >
              {/* glass glare */}
              <div
                style={{
                  position: "absolute",
                  inset: 0,
                  borderRadius: "50%",
                  background:
                    "radial-gradient(circle at 32% 26%, rgba(255,255,255,0.38), rgba(255,255,255,0) 42%)",
                }}
              />
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
