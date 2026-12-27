import { AppearancePanel } from "./AppearancePanel";
import { EnvironmentPanel } from "./EnvironmentPanel";
import { AboutPanel } from "./AboutPanel";
import { BrandMark } from "../../shell/BrandMark.tsx";
import "./settings.css";

const SECTIONS: readonly { id: string; index: string; label: string }[] = [
  { id: "settings-appearance", index: "01", label: "外观与交互" },
  { id: "settings-environment", index: "02", label: "环境检查" },
  { id: "settings-about", index: "03", label: "关于与诊断" },
];

export default function SettingsView() {
  return (
    <div className="se-settings">
      <header className="se-settings__hero">
        <div>
          <span className="se-settings__eyebrow">SETTINGS / 本机工作台</span>
          <h1>设置与诊断</h1>
          <p>调整这台设备上的外观，检查真实运行环境，并在需要时导出一份不包含密钥与任务内容的诊断包。</p>
        </div>
        <nav className="se-settings__toc" aria-label="本页分区">
          {SECTIONS.map((section) => (
            <button key={section.id} type="button" onClick={() => document.getElementById(section.id)?.scrollIntoView({ block: "start" })}>
              <span aria-hidden="true">{section.index}</span>{section.label}
            </button>
          ))}
        </nav>
      </header>

      <AppearancePanel />
      <div className="se-settings__rule" aria-hidden="true" />
      <EnvironmentPanel />
      <div className="se-settings__rule" aria-hidden="true" />
      <AboutPanel />

      <footer className="se-settings__footer">
        <BrandMark className="se-settings__footer-mark" />
        <p>偏好保存在本机应用数据目录；环境检查只读；诊断包只在本机导出。这些操作都不会修改项目文件或上传数据。</p>
      </footer>
    </div>
  );
}
