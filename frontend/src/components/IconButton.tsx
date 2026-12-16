import { useId, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { Icon, type IconName } from "./Icon";
import styles from "./IconButton.module.css";

interface Props {
  icon: IconName;
  /** The action's name: read out by screen readers and shown on hover or keyboard focus. */
  label: string;
  onClick: () => void;
}

/** A small icon-only button whose name appears in a tip on hover and on keyboard focus. The tip
 * is drawn on the page itself (not inside the button) so a scrolling table can't cut it off. */
export function IconButton({ icon, label, onClick }: Props) {
  const button = useRef<HTMLButtonElement>(null);
  const tip = useRef<HTMLSpanElement>(null);
  const [at, setAt] = useState<{ x: number; y: number; below: boolean } | null>(
    null,
  );
  const id = useId();

  function show() {
    const box = button.current?.getBoundingClientRect();
    if (!box) return;
    const below = box.top < 44;
    setAt({
      x: box.left + box.width / 2,
      y: below ? box.bottom + 6 : box.top - 6,
      below,
    });
  }
  const hide = () => setAt(null);

  // Keep the tip inside the window when the button sits near its edge.
  useLayoutEffect(() => {
    const el = tip.current;
    if (!at || !el) return;
    const box = el.getBoundingClientRect();
    const edge = 8;
    let shift = 0;
    if (box.left < edge) shift = edge - box.left;
    else if (box.right > window.innerWidth - edge)
      shift = window.innerWidth - edge - box.right;
    if (shift) el.style.marginLeft = `${shift}px`;
  }, [at]);

  // A tip left on screen while the page scrolls would float away from its button.
  useLayoutEffect(() => {
    if (!at) return;
    window.addEventListener("scroll", hide, true);
    return () => window.removeEventListener("scroll", hide, true);
  }, [at]);

  return (
    <>
      <button
        ref={button}
        type="button"
        className={`btn btn-ghost btn-sm ${styles.button}`}
        aria-label={label}
        aria-describedby={at ? id : undefined}
        onMouseEnter={show}
        onMouseLeave={hide}
        onFocus={(e) => {
          if (e.currentTarget.matches(":focus-visible")) show();
        }}
        onBlur={hide}
        onKeyDown={(e) => {
          if (e.key === "Escape") hide();
        }}
        onClick={() => {
          hide();
          onClick();
        }}
      >
        <Icon name={icon} />
      </button>
      {at &&
        createPortal(
          <span
            ref={tip}
            id={id}
            role="tooltip"
            className={`${styles.tip} ${at.below ? styles.below : ""}`}
            style={{ left: at.x, top: at.y }}
          >
            {label}
          </span>,
          document.body,
        )}
    </>
  );
}
