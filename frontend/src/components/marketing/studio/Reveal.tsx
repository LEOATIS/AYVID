"use client";

import { useEffect, useRef, useState, type CSSProperties, type ElementType, type ReactNode } from "react";
import clsx from "clsx";

/**
 * Fades an element up out of a soft blur the first time it scrolls into view.
 * The hidden state only applies once the boot script has set
 * html[data-reveal="on"], so without JavaScript, or with reduced motion,
 * everything is simply visible.
 */
export function Reveal({
  as,
  delay = 0,
  className,
  style,
  children,
  ...rest
}: {
  as?: ElementType;
  delay?: number;
  className?: string;
  style?: CSSProperties;
  children?: ReactNode;
  [key: string]: unknown;
}) {
  const Tag = (as ?? "div") as ElementType;
  const ref = useRef<HTMLElement | null>(null);
  const [shown, setShown] = useState(false);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (typeof IntersectionObserver === "undefined") {
      setShown(true);
      return;
    }
    const io = new IntersectionObserver(
      (entries) => {
        for (const e of entries) {
          if (e.isIntersecting) {
            setShown(true);
            io.disconnect();
          }
        }
      },
      { threshold: 0.2, rootMargin: "0px 0px -8% 0px" },
    );
    io.observe(el);
    return () => io.disconnect();
  }, []);

  return (
    <Tag
      ref={ref}
      className={clsx("reveal-in", shown && "is-in", className)}
      style={{ ...style, ["--d" as string]: `${delay}s` }}
      {...rest}
    >
      {children}
    </Tag>
  );
}
