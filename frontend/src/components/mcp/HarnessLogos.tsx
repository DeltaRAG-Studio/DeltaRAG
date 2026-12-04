export function HarnessLogo({ id, className = "h-5 w-5" }: { id: string; className?: string }) {
  switch (id) {
    case "cursor":
      return (
        <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
          <path
            d="M12 2L20.5 7V17L12 22L3.5 17V7L12 2Z"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinejoin="round"
          />
          <path
            d="M12 2V12M12 12L20.5 7M12 12L3.5 7M12 12L17.5 15.2"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinecap="round"
          />
          <circle cx="12" cy="12" r="2.1" fill="currentColor" />
        </svg>
      );

    case "claude_desktop":
    case "claude_code":
      return (
        <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
          <path
            d="M12 2.5L13.6 8.6L18.8 5.2L15.4 10.4L21.5 12L15.4 13.6L18.8 18.8L13.6 15.4L12 21.5L10.4 15.4L5.2 18.8L8.6 13.6L2.5 12L8.6 10.4L5.2 5.2L10.4 8.6L12 2.5Z"
            fill="#D97757"
          />
        </svg>
      );

    case "vscode":
      return (
        <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
          <path
            d="M17.5 3L21 4.8V19.2L17.5 21L8.8 13.8L5 16.7L3 15.5V8.5L5 7.3L8.8 10.2L17.5 3Z"
            fill="#007ACC"
          />
          <path d="M17.5 7.6L11.8 12L17.5 16.4V7.6Z" fill="var(--surface-card)" />
        </svg>
      );

    case "windsurf":
      return (
        <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
          <path
            d="M4 17.5C6.5 10.5 10 6 16.5 4.5C15 9.5 14 13 15.5 17.5H4Z"
            fill="#09B6A2"
          />
          <path
            d="M11 19.5C13 14.5 16 11 20.5 9.8C19.5 13.8 19 16.5 20 19.5H11Z"
            fill="#09B6A2"
            fillOpacity="0.6"
          />
        </svg>
      );

    case "codex":
      return (
        <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
          <rect
            x="2.5"
            y="4"
            width="19"
            height="16"
            rx="3.5"
            stroke="currentColor"
            strokeWidth="1.6"
          />
          <path
            d="M7.5 9.5L10.5 12L7.5 14.5M12.5 14.5H16.5"
            stroke="currentColor"
            strokeWidth="1.7"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      );

    default:
      return (
        <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
          <circle cx="12" cy="12" r="8" stroke="currentColor" strokeWidth="1.6" />
        </svg>
      );
  }
}
