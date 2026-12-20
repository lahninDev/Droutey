/**
 * Droutey design tokens (docs/UI_REDESIGN.md §4). The ONLY file allowed to contain raw colour values.
 *
 * Components use Mantine palettes (`oasis` = primary teal, `leaf`, `ochre`, `ember`, cool `gray`/`dark` neutrals)
 * or the semantic `--dr-*` CSS variables emitted by `cssVariablesResolver` below.
 */
import {
  createTheme,
  defaultVariantColorsResolver,
  type CSSVariablesResolver,
  type MantineColorsTuple,
  type VariantColorsResolver,
} from "@mantine/core";

// Shade 6 = light-mode token, shade 4 = dark-mode token (primaryShade below).
const oasis: MantineColorsTuple = [
  "#E6FAF7", "#C4F1EA", "#8FE5DA", "#5FD9CB", "#2EC4B4",
  "#14A394", "#0F766E", "#0C5F59", "#094944", "#063330",
];
const leaf: MantineColorsTuple = [
  "#EEF8EF", "#D5EFD8", "#AEDFB4", "#84D08E", "#5BC46A",
  "#3E9E4C", "#2F7D3A", "#25652F", "#1C4D24", "#133619",
];
const ochre: MantineColorsTuple = [
  "#FDF5E7", "#FBE7C4", "#F7D48F", "#F5C36B", "#F2B24C",
  "#C9800F", "#A0570A", "#834708", "#663706", "#4A2804",
];
const ember: MantineColorsTuple = [
  "#FEF0EF", "#FDD9D6", "#FBB3AD", "#FA9089", "#F87368",
  "#D83A2E", "#B42318", "#931C13", "#72160F", "#52100B",
];
// Cool, slightly green-tinted neutrals (light mode)…
const mist: MantineColorsTuple = [
  "#F5F7F6", "#ECF0EF", "#E3E8E6", "#DCE3E1", "#C9D2CF",
  "#A3AFAB", "#56635F", "#3E4A47", "#2A3431", "#18211F",
];
// …and dark mode (Mantine: dark[0] text, dark[2] dimmed, dark[4] borders, dark[6] inputs, dark[7] body).
const night: MantineColorsTuple = [
  "#E5ECEA", "#C3CDCA", "#98A6A2", "#6F7D79", "#29332F",
  "#232B29", "#1C2423", "#151B1A", "#0E1312", "#090C0C",
];

const FONT_UI = '"Inter Variable", Inter, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif';
const FONT_MONO = '"JetBrains Mono Variable", "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace';
// Headings and the wordmark use the UI font too (no display serif): a quieter, tool-like identity.
const FONT_DISPLAY = FONT_UI;

// Filled components in the Droutey palettes are dark (shade 6) in light mode and light (shade 4) in dark mode, so their
// text colour must flip with the scheme. Mantine's autoContrast is computed once in JS, hence a CSS variable instead.
const SCHEME_FILLS = new Set(["oasis", "leaf", "ochre", "ember"]);
const variantColorResolver: VariantColorsResolver = (input) => {
  const base = defaultVariantColorsResolver(input);
  const color = input.color ?? input.theme.primaryColor;
  if ((input.variant === "filled" || input.variant === undefined) && SCHEME_FILLS.has(color)) {
    return { ...base, color: "var(--dr-on-fill)" };
  }
  return base;
};

export const theme = createTheme({
  primaryColor: "oasis",
  primaryShade: { light: 6, dark: 4 },
  colors: { oasis, leaf, ochre, ember, gray: mist, dark: night },
  fontFamily: FONT_UI,
  fontFamilyMonospace: FONT_MONO,
  fontSizes: { xs: "12px", sm: "13px", md: "14px", lg: "16px", xl: "20px" },
  lineHeights: { xs: "1.4", sm: "1.45", md: "1.5", lg: "1.5", xl: "1.4" },
  headings: {
    fontFamily: FONT_UI,
    fontWeight: "600",
    sizes: {
      h1: { fontSize: "28px", lineHeight: "1.25" },
      h2: { fontSize: "20px", lineHeight: "1.3" },
      h3: { fontSize: "16px", lineHeight: "1.35" },
      h4: { fontSize: "14px", lineHeight: "1.4" },
    },
  },
  spacing: { xs: "8px", sm: "12px", md: "16px", lg: "24px", xl: "32px" },
  radius: { xs: "4px", sm: "6px", md: "10px", lg: "14px", xl: "20px" },
  defaultRadius: "md",
  shadows: {
    xs: "0 1px 2px rgba(16, 32, 28, 0.06)",
    sm: "0 1px 2px rgba(16, 32, 28, 0.06), 0 4px 16px rgba(16, 32, 28, 0.05)",
    md: "0 2px 4px rgba(16, 32, 28, 0.07), 0 8px 24px rgba(16, 32, 28, 0.07)",
    lg: "0 4px 8px rgba(16, 32, 28, 0.08), 0 16px 40px rgba(16, 32, 28, 0.09)",
    xl: "0 8px 16px rgba(16, 32, 28, 0.1), 0 24px 56px rgba(16, 32, 28, 0.12)",
  },
  focusRing: "auto",
  cursorType: "pointer",
  respectReducedMotion: true,
  variantColorResolver,
  components: {
    Card: { defaultProps: { radius: "lg", withBorder: true, padding: "lg", shadow: "sm" } },
    Paper: { defaultProps: { radius: "lg" } },
    Modal: { defaultProps: { radius: "lg", centered: true, overlayProps: { blur: 2 } } },
    Drawer: { defaultProps: { position: "right" } },
    Badge: { defaultProps: { radius: "sm", variant: "light" } },
    Tooltip: { defaultProps: { withArrow: true, openDelay: 300 } },
    Table: { defaultProps: { verticalSpacing: "sm", highlightOnHover: true } },
  },
  other: { fontDisplay: FONT_DISPLAY },
});

/** Semantic tokens (UI_REDESIGN §4.1) plus Mantine base variables tuned to them. */
export const cssVariablesResolver: CSSVariablesResolver = () => ({
  variables: {
    "--dr-font-display": FONT_DISPLAY,
    "--dr-sun": "#E9A23B",
    "--dr-motion-fast": "120ms",
    "--dr-motion-base": "180ms",
    "--dr-motion-slow": "260ms",
    "--dr-ease": "cubic-bezier(0.2, 0.8, 0.2, 1)",
    "--dr-content-max": "1440px",
  },
  light: {
    "--dr-bg": "#F5F7F6",
    "--dr-surface": "#FFFFFF",
    "--dr-surface-2": "#ECF0EF",
    "--dr-border": "#DCE3E1",
    "--dr-border-strong": "#7D8986",
    "--dr-text": "#18211F",
    "--dr-text-muted": "#56635F",
    "--dr-brand": "#0F766E",
    "--dr-brand-soft": "rgba(15, 118, 110, 0.1)",
    // Small brand-coloured text (captions, links in dense rows): >= 4.5:1 on every light surface.
    "--dr-brand-text": "#0C5F59",
    "--dr-on-fill": "#FFFFFF",
    "--dr-flow": "#0F766E",
    "--dr-flow-soft": "rgba(15, 118, 110, 0.12)",
    "--dr-success": "#2F7D3A",
    "--dr-warning": "#A0570A",
    "--dr-danger": "#B42318",
    "--mantine-color-body": "#FFFFFF",
    "--mantine-color-text": "#18211F",
    "--mantine-color-dimmed": "#56635F",
    "--mantine-color-default-border": "#DCE3E1",
    "--mantine-color-placeholder": "#6E7B77",
    // Light-variant text (badges, active nav, light buttons) one shade darker than Mantine's default for AA contrast.
    "--mantine-color-oasis-light-color": "var(--mantine-color-oasis-7)",
    "--mantine-color-leaf-light-color": "var(--mantine-color-leaf-7)",
    "--mantine-color-ochre-light-color": "var(--mantine-color-ochre-7)",
    "--mantine-color-ember-light-color": "var(--mantine-color-ember-7)",
  },
  dark: {
    "--dr-bg": "#0E1312",
    "--dr-surface": "#151B1A",
    "--dr-surface-2": "#1C2423",
    "--dr-border": "#29332F",
    "--dr-border-strong": "#66746F",
    "--dr-text": "#E5ECEA",
    "--dr-text-muted": "#98A6A2",
    "--dr-brand": "#2EC4B4",
    "--dr-brand-soft": "rgba(46, 196, 180, 0.14)",
    "--dr-brand-text": "#5FD9CB",
    "--dr-on-fill": "#0E1312",
    "--dr-flow": "#2EC4B4",
    "--dr-flow-soft": "rgba(46, 196, 180, 0.16)",
    "--dr-success": "#5BC46A",
    "--dr-warning": "#F2B24C",
    "--dr-danger": "#F87368",
    "--mantine-color-body": "#151B1A",
    "--mantine-color-text": "#E5ECEA",
    "--mantine-color-dimmed": "#98A6A2",
    "--mantine-color-default-border": "#29332F",
    "--mantine-color-placeholder": "#7D8A86",
    // With primaryShade.dark = 4 Mantine derives outline / light-variant text from shade 0 (near white): pin them.
    "--mantine-color-oasis-outline": "var(--mantine-color-oasis-4)",
    "--mantine-color-leaf-outline": "var(--mantine-color-leaf-4)",
    "--mantine-color-ochre-outline": "var(--mantine-color-ochre-4)",
    "--mantine-color-ember-outline": "var(--mantine-color-ember-4)",
    "--mantine-color-oasis-light-color": "var(--mantine-color-oasis-3)",
    "--mantine-color-leaf-light-color": "var(--mantine-color-leaf-4)",
    "--mantine-color-ochre-light-color": "var(--mantine-color-ochre-4)",
    "--mantine-color-ember-light-color": "var(--mantine-color-ember-3)",
    // Dark mode separates surfaces with borders, not shadows (UI_REDESIGN §4.3).
    "--mantine-shadow-xs": "none",
    "--mantine-shadow-sm": "none",
    "--mantine-shadow-md": "none",
    "--mantine-shadow-lg": "0 8px 32px rgba(0, 0, 0, 0.45)",
    "--mantine-shadow-xl": "0 12px 48px rgba(0, 0, 0, 0.5)",
  },
});
