import { useEffect, useState } from "react";
import { getMe } from "./api";
import { Login } from "./Login";
import { Home } from "./Home";
import { Review } from "./Review";
import { Admin } from "./Admin";

type Screen = "loading" | "login" | "home" | "review" | "admin";

/**
 * Top-level router for the review console:
 *   not authed            -> <Login>
 *   authed, at home        -> <Home>  (upload · dashboard · 9am timer · continue/new)
 *   authed, reviewing      -> <Review> (the deck; verdicts auto-save, push is explicit)
 * The session cookie (set by /api/login) expires at 9am, after which /api/* returns
 * 401 and the user is bounced back to <Login> on the next load.
 */
export default function App() {
  const [screen, setScreen] = useState<Screen>("loading");
  const [user, setUser] = useState("");
  const [admin, setAdmin] = useState(false);

  useEffect(() => {
    getMe()
      .then((s) => {
        if (s.authed && s.user) { setUser(s.user); setAdmin(!!s.admin); setScreen(s.admin ? "admin" : "home"); }
        else setScreen("login");
      })
      .catch(() => setScreen("login"));
  }, []);

  if (screen === "loading") {
    return (
      <div className="h-screen w-screen bg-black text-white/40 font-mono grid place-items-center tracking-[0.3em]">
        LOADING…
      </div>
    );
  }
  if (screen === "login") {
    return <Login onLogin={(s) => { setUser(s.user || ""); setAdmin(!!s.admin); setScreen(s.admin ? "admin" : "home"); }} />;
  }
  if (screen === "home") {
    return (
      <Home
        user={user}
        admin={admin}
        onContinue={() => setScreen("review")}
        onAdmin={() => setScreen("admin")}
        onLoggedOut={() => { setUser(""); setAdmin(false); setScreen("login"); }}
      />
    );
  }
  if (screen === "admin") {
    return admin
      ? <Admin me={user} onReview={() => setScreen("review")}
               onLoggedOut={() => { setUser(""); setAdmin(false); setScreen("login"); }} />
      : <Home user={user} admin={admin} onContinue={() => setScreen("review")}
              onAdmin={() => setScreen("admin")}
              onLoggedOut={() => { setUser(""); setAdmin(false); setScreen("login"); }} />;
  }
  // back from the review deck → admin's panel, reviewer's home
  return <Review onHome={() => setScreen(admin ? "admin" : "home")} />;
}
