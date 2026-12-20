import logoFull from "../assets/logo-mark.svg";
import logoSmall from "../assets/logo-mark-small.svg";

interface LogoProps {
  size?: number;
  /** `auto` uses the simplified mark below 24 px (UI_REDESIGN §3). */
  variant?: "full" | "small" | "auto";
  /** Empty string = decorative (e.g. next to the visible wordmark). */
  alt?: string;
}

export function Logo({ size = 32, variant = "auto", alt = "Droutey" }: LogoProps) {
  const useSmall = variant === "small" || (variant === "auto" && size < 24);
  return (
    <img
      src={useSmall ? logoSmall : logoFull}
      width={size}
      height={size}
      alt={alt}
      aria-hidden={alt === "" ? true : undefined}
      style={{ display: "block", flex: "none" }}
    />
  );
}
