/**
 * The handful of icons this app needs, as inline SVG.
 *
 * Inline rather than an icon package: seven glyphs do not justify a
 * dependency, and `currentColor` means they inherit whatever the surrounding
 * text is doing without a wrapper. Emoji were the alternative and they render
 * differently on every platform.
 */

type Props = {
  name: Name;
  size?: number;
  className?: string;
};

export type Name =
  | "sparkle"
  | "send"
  | "chevron"
  | "check"
  | "alert"
  | "bag"
  | "clock"
  | "user"
  | "menu"
  | "plus"
  | "mic"
  | "speaker"
  | "muted";

const PATHS: Record<Name, React.ReactNode> = {
  sparkle: (
    <path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z" />
  ),
  send: <path d="M5 12h14M13 6l6 6-6 6" />,
  chevron: <path d="M9 6l6 6-6 6" />,
  check: <path d="M20 6L9 17l-5-5" />,
  alert: <path d="M12 8v5M12 16.5v.5M10.3 3.9L2.4 18a1.9 1.9 0 001.7 2.9h15.8a1.9 1.9 0 001.7-2.9L13.7 3.9a1.9 1.9 0 00-3.4 0z" />,
  bag: <path d="M6 7h12l-1 13H7L6 7zM9 7V5a3 3 0 016 0v2" />,
  clock: <path d="M12 7v5l3 2M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />,
  user: <path d="M20 21v-2a4 4 0 00-4-4H8a4 4 0 00-4 4v2M12 11a4 4 0 100-8 4 4 0 000 8z" />,
  menu: <path d="M4 7h16M4 12h16M4 17h16" />,
  plus: <path d="M12 5v14M5 12h14" />,
  mic: (
    <>
      <path d="M12 2a3 3 0 00-3 3v7a3 3 0 006 0V5a3 3 0 00-3-3z" />
      <path d="M19 10v2a7 7 0 01-14 0v-2M12 19v3" />
    </>
  ),
  speaker: (
    <>
      <path d="M11 5L6 9H2v6h4l5 4V5z" />
      <path d="M15.5 8.5a5 5 0 010 7M18.5 5.5a9 9 0 010 13" />
    </>
  ),
  muted: (
    <>
      <path d="M11 5L6 9H2v6h4l5 4V5z" />
      <path d="M22 9l-6 6M16 9l6 6" />
    </>
  ),
};

export function Icon({ name, size = 16, className }: Props) {
  return (
    <svg
      className={className}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {PATHS[name]}
    </svg>
  );
}
