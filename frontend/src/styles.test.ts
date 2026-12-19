import { readFileSync } from "node:fs";
import { expect, it } from "vitest";

function luminance(hex: string) {
  return [1, 3, 5].map((offset) => parseInt(hex.slice(offset, offset + 2), 16) / 255)
    .map((channel) => channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4)
    .reduce((sum, channel, index) => sum + channel * [0.2126, 0.7152, 0.0722][index], 0);
}

it("meets 4.5:1 for primary text, controls and status text in both themes", () => {
  const css = readFileSync(new URL("./styles.css", import.meta.url), "utf8");
  for (const selector of [":root", '[data-theme="dark"]']) {
    const palette = css.split(selector + " {")[1].split("}")[0];
    const token = (name: string) => new RegExp("--" + name + ":\\s*(#[a-f\\d]{6})", "i").exec(palette)![1];
    for (const [foreground, background] of [
      ["ink", "background"], ["muted", "panel"], ["muted", "subtle"], ["accent-text", "accent"],
      ["accent", "accent-soft"], ["warning", "warning-bg"], ["success", "success-bg"], ["danger", "danger-bg"],
    ]) {
      const colors = [luminance(token(foreground)), luminance(token(background))];
      expect((Math.max(...colors) + 0.05) / (Math.min(...colors) + 0.05), selector + " " + foreground).toBeGreaterThanOrEqual(4.5);
    }
  }
});
