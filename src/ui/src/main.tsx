import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";

type RoleSnapshot = {
  role?: string;
  model?: string;
  executor?: string;
  extends?: string;
  version?: string;
};
type RunState = { run_id?: string; status?: string };

function App() {
  const [state, setState] = useState<RunState | null>(null);
  const [roles, setRoles] = useState<RoleSnapshot[]>([]);

  useEffect(() => {
    let active = true;
    fetch("/data/state.json")
      .then((response) => (response.ok ? response.json() : null))
      .then((value) => active && setState(value))
      .catch(() => active && setState(null));
    fetch("/data/manifest.json")
      .then((response) => (response.ok ? response.json() : null))
      .then((value) => active && setRoles(Array.isArray(value?.roles) ? value.roles : []))
      .catch(() => active && setRoles([]));
    return () => {
      active = false;
    };
  }, []);

  return (
    <main>
      <h1>SE run view</h1>
      <p>run: {state?.run_id ?? "—"}</p>
      <p>status: {state?.status ?? "—"}</p>
      {roles.length > 0 && (
        <ul>
          {roles.map((r, i) => (
            <li key={r.role ?? i}>
              {r.role ?? "—"} ({r.executor ?? "—"} / {r.model ?? "—"}
              {r.extends ? ` · extends ${r.extends}@${r.version ?? "?"}` : ""})
            </li>
          ))}
        </ul>
      )}
    </main>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
