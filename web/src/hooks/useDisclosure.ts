import {
  useEffect,
  useId,
  useRef,
  useState,
  type FocusEvent,
  type KeyboardEvent,
} from "react";

// The open/close behaviour of an inline disclosure panel (design-system 7.8),
// shared by the Library's Filter panel and the Search channel picker: the button
// carries aria-expanded/aria-controls; a click outside, focus leaving both the
// button and the panel, and Escape close it; Escape returns focus to the button.
export function useDisclosure() {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const buttonRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);

  // A click anywhere outside the button and the panel closes it.
  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: PointerEvent) => {
      const target = e.target;
      if (!(target instanceof Node)) return;
      if (
        buttonRef.current?.contains(target) ||
        panelRef.current?.contains(target)
      )
        return;
      setOpen(false);
    };
    document.addEventListener("pointerdown", onPointerDown);
    return () => document.removeEventListener("pointerdown", onPointerDown);
  }, [open]);

  const closeOnFocusOut = (e: FocusEvent) => {
    const next = e.relatedTarget;
    if (!(next instanceof Node)) return;
    if (buttonRef.current?.contains(next) || panelRef.current?.contains(next))
      return;
    setOpen(false);
  };

  const closeOnEscape = (e: KeyboardEvent) => {
    if (e.key !== "Escape" || !open) return;
    e.preventDefault();
    setOpen(false);
    buttonRef.current?.focus();
  };

  return {
    open,
    buttonRef,
    buttonProps: {
      ref: buttonRef,
      "aria-expanded": open,
      "aria-controls": panelId,
      onClick: () => setOpen(!open),
      onBlur: closeOnFocusOut,
      onKeyDown: closeOnEscape,
    },
    panelProps: {
      ref: panelRef,
      id: panelId,
      hidden: !open,
      onBlur: closeOnFocusOut,
      onKeyDown: closeOnEscape,
    },
  };
}
