const PATHS = {
  shield: "M12 3l7.5 2.8v5.4c0 4.6-3.1 7.9-7.5 9.8-4.4-1.9-7.5-5.2-7.5-9.8V5.8L12 3zM8.8 12l2.3 2.3 4.3-4.6",
  chat: "M4 5h16v11H9.5L5 20v-4H4z",
  approve: "M20 11v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h9M9 11l3 3 8-9",
  chart: "M4 20h16M7 16v-5M12 16V6M17 16v-8",
  log: "M6 3h9l4 4v14H6zM14 3v5h5M9 12h7M9 16h7",
  person: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM5 20c.6-3.4 3.4-5 7-5s6.4 1.6 7 5",
  headset: "M4 15v-3a8 8 0 0 1 16 0v3M4 14h2.5v5.5H5a1 1 0 0 1-1-1zM20 14h-2.5v5.5H19a1 1 0 0 0 1-1z",
  search: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM16.2 16.2L20.5 20.5",
  warning: "M12 4L2.8 20h18.4zM12 10v4.5M12 17.3v.1",
  cross: "M6.5 6.5l11 11M17.5 6.5l-11 11",
  tick: "M5 12.5l4.5 4.5L19 7.5",
  lock: "M6 11h12v9H6zM8.5 11V8a3.5 3.5 0 0 1 7 0v3",
  erase: "M4.5 7h15M9.5 7V4.5h5V7M6.5 7l1 13h9l1-13M10.5 11v5.5M13.5 11v5.5",
  hidden: "M4 4l16 16M9.9 5.7A9.5 9.5 0 0 1 12 5.5c5 0 8 4 9 6.5a13 13 0 0 1-2.7 3.8M6.4 7.7A13 13 0 0 0 3 12c1 2.5 4 6.5 9 6.5a9 9 0 0 0 4-.9M10 10.2a2.7 2.7 0 0 0 3.8 3.8",
  clock: "M12 20.5a8.5 8.5 0 1 0 0-17 8.5 8.5 0 0 0 0 17zM12 7.5V12l3 2",
} as const;

export type IconName = keyof typeof PATHS;

export function Icon({ name, size = 18 }: { name: IconName; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={PATHS[name]} />
    </svg>
  );
}
