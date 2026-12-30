import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { BrandMark } from "../shell";

describe("BrandMark", () => {
  it("renders the approved river logo instead of the old SE monogram", () => {
    const { container } = render(<BrandMark className="se-shell__brand-mark" />);
    const mark = container.querySelector<HTMLElement>(".se-shell__brand-mark");
    expect(mark).not.toBeNull();
    expect(mark).toHaveClass("se-brand-mark");
    expect(mark).toHaveAttribute("aria-hidden", "true");
    expect(mark).not.toHaveTextContent("SE");

    const image = mark?.querySelector("img");
    expect(image).not.toBeNull();
    expect(image?.getAttribute("alt")).toBe("");
    expect(image?.getAttribute("draggable")).toBe("false");
    expect(image?.getAttribute("src")).toMatch(/se-workflow-mark\.svg/);
  });
});
