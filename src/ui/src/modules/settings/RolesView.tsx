import { useEffect, useState } from "react";
import { ROLE_FILES, type RoleCode, type RoleFile, type RolesCatalog } from "../../../shared/roles-contract";
import { apiRequest } from "../../shell/preferences";
import { Button, Callout } from "../../shared/ui";
import { RoleAvatar } from "./RoleAvatar";
import "./settings.css";
import "./roles.css";

type LoadState = "loading" | "ready" | "error";

export default function RolesView() {
  const [catalog, setCatalog] = useState<RolesCatalog | null>(null);
  const [state, setState] = useState<LoadState>("loading");
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const [roleCode, setRoleCode] = useState<RoleCode>("pm");
  const [fileName, setFileName] = useState<RoleFile>("role.yaml");

  useEffect(() => {
    let active = true;
    setState("loading");
    setError("");
    apiRequest<RolesCatalog>("/api/roles")
      .then((data) => {
        if (!active) return;
        setCatalog(data);
        setState("ready");
      })
      .catch((reason: unknown) => {
        if (!active) return;
        setError(reason instanceof Error ? reason.message : "没有读到角色配置");
        setState("error");
      });
    return () => { active = false; };
  }, [reload]);

  const role = catalog?.roles.find((item) => item.code === roleCode) ?? catalog?.roles[0];
  const file = role?.files.find((item) => item.name === fileName) ?? role?.files[0];

  return (
    <div className="se-settings se-roles">
      <header className="se-settings__hero">
        <div>
          <span className="se-settings__eyebrow">SETTINGS / 角色</span>
          <h1>角色</h1>
          <p>8 个固定角色，点击查看对应配置文件。</p>
        </div>
      </header>

      {state === "loading" ? (
        <div className="se-settings__section se-roles__loading" role="status" aria-live="polite">
          <span className="se-settings__spinner" aria-hidden="true" />
          <span>正在读取角色配置…</span>
        </div>
      ) : null}

      {state === "error" ? (
        <Callout
          tone="error"
          title="角色配置读取失败"
          action={<Button variant="secondary" size="sm" onClick={() => setReload((value) => value + 1)}>重试</Button>}
        >
          {error}
        </Callout>
      ) : null}

      {state === "ready" && catalog && role && file ? (
        <section className="se-settings__section se-roles__workspace" aria-label="角色与配置">
          <aside className="se-roles__list" aria-label="角色列表">
            {catalog.roles.map((item) => (
              <button
                key={item.code}
                type="button"
                className="se-roles__role"
                aria-pressed={item.code === role.code}
                onClick={() => { setRoleCode(item.code); setFileName("role.yaml"); }}
              >
                <RoleAvatar code={item.code} size="md" />
                <span className="se-roles__role-text">
                  <span className="se-roles__role-name">{item.name}</span>
                  <code className="se-roles__role-code">{item.code}</code>
                </span>
              </button>
            ))}
          </aside>

          <div className="se-roles__detail">
            <header className="se-roles__detail-head">
              <RoleAvatar code={role.code} size="lg" />
              <div>
                <h2>{role.name}</h2>
                <code>{role.code}</code>
              </div>
            </header>

            <div className="se-roles__tabs" role="tablist" aria-label="配置文件">
              {ROLE_FILES.map((name) => (
                <button
                  key={name}
                  id={`role-tab-${role.code}-${name}`}
                  type="button"
                  role="tab"
                  aria-selected={name === file.name}
                  aria-controls="role-file-panel"
                  tabIndex={name === file.name ? 0 : -1}
                  onClick={() => setFileName(name)}
                >
                  {name}
                </button>
              ))}
            </div>

            <pre
              id="role-file-panel"
              className="se-roles__code"
              role="tabpanel"
              aria-labelledby={`role-tab-${role.code}-${file.name}`}
              tabIndex={0}
            >
              <code>{file.content}</code>
            </pre>
          </div>
        </section>
      ) : null}
    </div>
  );
}
