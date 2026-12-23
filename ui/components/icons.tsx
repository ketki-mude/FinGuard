const PATHS = {
  shield: "M12 3l7.5 2.8v5.4c0 4.6-3.1 7.9-7.5 9.8-4.4-1.9-7.5-5.2-7.5-9.8V5.8L12 3zM8.8 12l2.3 2.3 4.3-4.6",
  chat: "M4 5h16v11H9.5L5 20v-4H4z",
  check: "M9 6h11M9 12h11M9 18h11M4 6l1 1 1.5-2M4 12l1 1 1.5-2M4 18l1 1 1.5-2",
  chart: "M4 20h16M7 16v-5M12 16V6M17 16v-8",
  log: "M6 3h9l4 4v14H6zM14 3v5h5M9 12h7M9 16h7",
} as const;

export function Icon({ name, size = 18 }: { name: keyof typeof PATHS; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={PATHS[name]} />
    </svg>
  );
}
