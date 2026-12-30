import markUrl from "./assets/se-workflow-mark.svg";
import "./brand-mark.css";

export interface BrandMarkProps {
  readonly className?: string;
}

/** Decorative product mark; the surrounding product name carries the accessible label. */
export function BrandMark({ className }: BrandMarkProps) {
  return (
    <span className={className ? `se-brand-mark ${className}` : "se-brand-mark"} data-se-brand-mark="river" aria-hidden="true">
      <img src={markUrl} alt="" draggable={false} />
    </span>
  );
}
