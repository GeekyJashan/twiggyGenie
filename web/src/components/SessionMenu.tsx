import { useEffect, useRef, useState } from "react";
import { Icon } from "./Icon";
import { describe, relativeTime, type Session } from "../sessions";

/** Switch between recent sessions, or start a fresh one. */
export function SessionMenu({
  sessions,
  activeId,
  onSwitch,
  onNewChat,
  onAddAccount,
  onForget,
}: {
  sessions: Session[];
  activeId: string | null;
  onSwitch: (id: string) => void;
  /** Same account, clean slate. */
  onNewChat: () => void;
  /** A different Twiggy user - this one does go via the auth screen. */
  onAddAccount: () => void;
  onForget: (id: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);

  // Close on an outside click or Escape, as any menu should.
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div className="sessions" ref={root}>
      <button
        className="ghost"
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="menu"
        aria-expanded={open}
      >
        <Icon name="clock" size={14} />
        Sessions
        <Icon name="chevron" size={12} className={open ? "flip" : ""} />
      </button>

      {open && (
        <div className="menu" role="menu">
          <button
            className="menu-new"
            onClick={() => {
              setOpen(false);
              onNewChat();
            }}
          >
            <Icon name="sparkle" size={13} />
            New chat
            <span className="menu-hint">same account</span>
          </button>
          <button
            className="menu-new secondary"
            onClick={() => {
              setOpen(false);
              onAddAccount();
            }}
          >
            <Icon name="user" size={13} />
            Add another account
          </button>

          {sessions.length > 0 && <div className="menu-label">Recent</div>}

          {sessions.map((s) => (
            <div
              key={s.id}
              className={`menu-row ${s.id === activeId ? "on" : ""}`}
            >
              <button
                className="menu-pick"
                onClick={() => {
                  setOpen(false);
                  onSwitch(s.id);
                }}
              >
                <span className="menu-title">{describe(s)}</span>
                <span className="menu-meta">
                  {s.profile.diet}
                  {s.profile.allergens.length > 0 &&
                    ` · no ${s.profile.allergens.join(", ")}`}
                  {" · "}
                  {s.profile.city} · {relativeTime(s.updatedAt)}
                </span>
              </button>
              <button
                className="menu-x"
                aria-label={`Forget ${describe(s)}`}
                title="Forget this session"
                onClick={(e) => {
                  e.stopPropagation();
                  onForget(s.id);
                }}
              >
                ×
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
