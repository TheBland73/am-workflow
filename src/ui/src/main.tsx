import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";

type RunState = { run_id?: string; status?: string };

function App() {
  const [state, setState] = useState<RunState | null>(null);

  useEffect(() => {
    let active = true;
    fetch("/data/state.json")
      .then((response) => (response.ok ? response.json() : null))
      .then((value) => active && setState(value))
      .catch(() => active && setState(null));
    return () => {
      active = false;
    };
  }, []);

  return (
    <main>
      <h1>SE run view</h1>
      <p>run: {state?.run_id ?? "—"}</p>
      <p>status: {state?.status ?? "—"}</p>
    </main>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
