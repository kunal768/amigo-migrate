import { cn } from "@/lib/utils"

/** A horizontally scrolling area (wide tables on small screens). Focusable, so it
    can be scrolled with the keyboard, and labelled for screen readers. */
export function ScrollRegion({ label, className, children, ...rest }: { label: string; className?: string; children: React.ReactNode } & React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div role="region" aria-label={label} tabIndex={0}
         className={cn("overflow-x-auto outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset", className)} {...rest}>
      {children}
    </div>
  )
}
