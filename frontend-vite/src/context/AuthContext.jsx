import { useEffect, useState } from "react";

import { apiRequest } from "../services/apiClient.js";
import { AuthContext } from "./auth-context.js";

// oauth2-proxy, in front of the app, owns login and logout. Its API routes
// (OAUTH2_PROXY_API_ROUTES=^/api/) answer 401 instead of redirecting, so an
// expired session shows up here as a 401 from /api/auth/me.
const LOGIN_RETRY_KEY = "uuid-toolkit-login-retry-at";
const LOGIN_RETRY_WINDOW_MS = 30_000;

function startLogin() {
  // Guard against a reload loop: if a fresh login still ends in a 401 (for
  // example, the app is misconfigured and never sees the identity headers),
  // stop and show the error instead of bouncing forever.
  let lastTry = 0;

  try {
    lastTry = Number(sessionStorage.getItem(LOGIN_RETRY_KEY)) || 0;
  } catch {
    // Storage unavailable: fall through and try once.
  }

  if (Date.now() - lastTry < LOGIN_RETRY_WINDOW_MS) {
    return false;
  }

  try {
    sessionStorage.setItem(LOGIN_RETRY_KEY, String(Date.now()));
  } catch {
    // Ignore; the redirect still works.
  }

  const here = window.location.pathname + window.location.search;
  // oauth2-proxy's sign-in page, which brings the person back to `here`.
  window.location.href = `/oauth2/sign_in?rd=${encodeURIComponent(here)}`;

  return true;
}

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  useEffect(() => {
    let cancelled = false;

    function checkIdentity() {
      return apiRequest("/api/auth/me")
        .then((data) => {
          if (!cancelled) {
            setUser(data);
            setError(null);
          }
        })
        .catch((requestError) => {
          if (cancelled) {
            return;
          }

          if (requestError.status === 401 && startLogin()) {
            return;
          }

          setError(requestError.message);
        });
    }

    // Re-check when the tab comes back into view, so a sign-out (or a role
    // change) made elsewhere shows up here instead of a stale "signed in as".
    function onVisible() {
      if (document.visibilityState === "visible") {
        checkIdentity();
      }
    }

    checkIdentity().finally(() => {
      if (!cancelled) {
        setLoading(false);
      }
    });

    document.addEventListener("visibilitychange", onVisible);

    return () => {
      cancelled = true;
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, []);

  function logout() {
    // Ends the oauth2-proxy session and lands on its sign-in page. The CILogon
    // session stays alive; that page's footer links to CILogon's logout.
    window.location.href = "/oauth2/sign_out";
  }

  const value = {
    user,
    loading,
    error,
    isAdmin: user?.role === "admin",
    logout,
  };

  return (
    <AuthContext.Provider value={value}>
      {children}
    </AuthContext.Provider>
  );
}
