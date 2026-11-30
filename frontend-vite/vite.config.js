import process from "node:process";
import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

// In production oauth2-proxy logs people in and forwards their identity to
// the backend as X-Forwarded-* headers. In `npm run dev` there is no
// oauth2-proxy, so the dev server adds those headers itself, from
// DEV_FORWARDED_* in frontend-vite/.env.local (see .env.example at the repo
// root). The backend still asks a real local OPA about every request.
function devIdentityHeaders(env) {
  const headers = {
    "X-Forwarded-Email": env.DEV_FORWARDED_EMAIL,
    "X-Forwarded-User": env.DEV_FORWARDED_USER,
    "X-Forwarded-Preferred-Username": env.DEV_FORWARDED_NAME,
    "X-Forwarded-Groups": env.DEV_FORWARDED_GROUPS,
  };

  return Object.fromEntries(
    Object.entries(headers).filter(([, value]) => value)
  );
}

export default defineConfig(({ mode }) => {
  // "" loads every variable, not only VITE_* ones; none of these reach the
  // browser bundle, they are used by the dev server's proxy only.
  const env = loadEnv(mode, process.cwd(), "");

  const backend = {
    target: "http://127.0.0.1:8000",
    changeOrigin: true,
    headers: devIdentityHeaders(env),
  };

  return {
    plugins: [react()],

    server: {
      proxy: {
        "/api": backend,
        "/docs": backend,
        "/openapi.json": backend,
      },
    },
  };
});
