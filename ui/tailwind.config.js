const roles = [
  "pri", "on-pri", "pri-c", "on-pri-c", "sec", "on-sec", "sec-c", "on-sec-c", "ter", "on-ter",
  "ter-c", "on-ter-c", "err", "on-err", "err-c", "on-err-c", "srf", "srf-0", "srf-1", "srf-2",
  "srf-3", "srf-4", "on-srf", "on-srf-v", "out", "out-v", "inv-srf", "inv-on-srf", "inv-pri",
  "scrim",
];

const springs = [
  "spatial-fast", "spatial-default", "spatial-slow", "effects-fast", "effects-default",
  "effects-slow",
];

const type = (size, line, tracking, weight = 400) => [
  `${size / 16}rem`,
  { lineHeight: `${line / 16}rem`, letterSpacing: `${tracking / size}em`, fontWeight: weight },
];

export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  darkMode: "class",
  theme: {
    borderRadius: {
      none: "0", xs: "4px", sm: "8px", md: "12px", lg: "16px", "lg-inc": "20px", xl: "28px",
      "xl-inc": "32px", xxl: "48px", full: "9999px",
    },
    colors: {
      transparent: "transparent",
      current: "currentColor",
      ...Object.fromEntries(roles.map((name) => [name, `var(--${name})`])),
    },
    fontFamily: {
      brand: ["Urbanist Variable", "Urbanist", "ui-sans-serif", "system-ui", "sans-serif"],
      plain: ["Manrope Variable", "Manrope", "ui-sans-serif", "system-ui", "sans-serif"],
      mono: ["Roboto Mono", "ui-monospace", "monospace"],
    },
    fontSize: {
      "display-l": type(57, 64, -0.25), "display-m": type(45, 52, 0), "display-s": type(36, 44, 0),
      "headline-l": type(32, 40, 0), "headline-m": type(28, 36, 0), "headline-s": type(24, 32, 0),
      "title-l": type(22, 28, 0), "title-m": type(16, 24, 0.15, 500),
      "title-s": type(14, 20, 0.1, 500), "body-l": type(16, 24, 0.5), "body-m": type(14, 20, 0.25),
      "body-s": type(12, 16, 0.4), "label-l": type(14, 20, 0.1, 500),
      "label-m": type(12, 16, 0.5, 500), "label-s": type(11, 16, 0.5, 500),
    },
    extend: {
      transitionTimingFunction: Object.fromEntries(springs.map((n) => [n, `var(--${n})`])),
      transitionDuration: Object.fromEntries(springs.map((n) => [n, `var(--${n}-d)`])),
    },
  },
  plugins: [],
};
