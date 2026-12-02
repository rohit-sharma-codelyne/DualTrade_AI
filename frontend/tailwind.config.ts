import type { Config } from "tailwindcss";
const config: Config = {
  darkMode: "class",
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        bg: { DEFAULT: "#070b14", panel: "#0d1424", raised: "#121b2f", line: "#1d2840" },
        accent: { DEFAULT: "#2f8cff", soft: "#1b3b66" },
        buy: { DEFAULT: "#16c784", soft: "#0f3b2c" },
        sell: { DEFAULT: "#ea3943", soft: "#3e1519" },
        warn: { DEFAULT: "#f5a524", soft: "#3d2b0b" },
        ink: { DEFAULT: "#e7ecf5", dim: "#94a0b8", faint: "#5d6a84" },
      },
      fontFamily: { mono: ["ui-monospace", "SFMono-Regular", "Menlo", "monospace"] },
    },
  },
  plugins: [],
};
export default config;
