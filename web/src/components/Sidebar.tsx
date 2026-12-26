import { Icon } from "./Icon";
import { describe, relativeTime, type Session } from "../sessions";
import type { Profile } from "../api";

/**
 * Session rail, in the place people already look for one.
 *
 * This replaced a dropdown in the top bar. A dropdown hides the history
 * behind a click and gives no sense of how many conversations exist, which
 * is the opposite of what a list of sessions is for.
 */
export function Sidebar({
  sessions,
  activeId,
  profile,
  open,
  onSwitch,
  onNewChat,
  onAddAccount,
  onForget,
  onSignOut,
  onClose,
}: {
  sessions: Session[];
  activeId: string | null;
  profile: Profile;
  /** Only meaningful on narrow screens, where the rail is a drawer. */
  open: boolean;
  onSwitch: (id: string) => void;
  onNewChat: () => void;
  onAddAccount: () => void;
  onForget: (id: string) => void;
  onSignOut: () => void;
  onClose: () => void;
}) {
  return (
    <>
      {open && <div className="scrim" onClick={onClose} aria-hidden="true" />}

      <aside className={`sidebar ${open ? "open" : ""}`}>
        <div className="side-top">
          <div className="wordmark">
            <span className="dot">
              <Icon name="sparkle" size={14} />
            </span>
            Twiggy <em>Genie</em>
          </div>

          <button className="new-chat" onClick={onNewChat}>
            <Icon name="sparkle" size={14} />
            New chat
          </button>
        </div>

        <nav className="side-list" aria-label="Recent sessions">
          {sessions.length > 0 && <div className="side-label">Recent</div>}

          {sessions.map((s) => (
            <div
              key={s.id}
              className={`side-row ${s.id === activeId ? "on" : ""}`}
            >
              <button className="side-pick" onClick={() => onSwitch(s.id)}>
                <span className="side-title">{describe(s)}</span>
                <span className="side-meta">
                  {s.profile.diet} · {s.profile.city} · {relativeTime(s.updatedAt)}
                </span>
              </button>
              <button
                className="side-x"
                aria-label={`Forget ${describe(s)}`}
                title="Forget this session"
                onClick={() => onForget(s.id)}
              >
                ×
              </button>
            </div>
          ))}

          {sessions.length === 0 && (
            <p className="side-empty">No conversations yet.</p>
          )}
        </nav>

        <div className="side-foot">
          <div className="side-acct">
            <span className="avatar-sm">
              {(profile.display_name || "G").slice(0, 1).toUpperCase()}
            </span>
            <span className="side-acct-text">
              <b>{profile.display_name || "Guest"}</b>
              <span>
                {profile.diet} · {profile.city}
              </span>
            </span>
          </div>
          <button className="ghost side-btn" onClick={onAddAccount}>
            <Icon name="user" size={13} />
            Add another account
          </button>
          <button className="ghost side-btn" onClick={onSignOut}>
            Sign out
          </button>
        </div>
      </aside>
    </>
  );
}
