/** Amigo's mark: chunks of data passing a gate. Two columns of cells wait on the
    left, a gate post, and the checked column on the right. Uses theme colors. */
export function Logo({ size = 24, className = "" }: { size?: number; className?: string }) {
  const cells = [4, 10, 16]
  return (
    <svg viewBox="0 0 24 24" width={size} height={size} aria-hidden className={`shrink-0 ${className}`}>
      <rect width="24" height="24" rx="6" className="fill-primary" />
      <g className="fill-primary-foreground">
        {cells.map((y) => (
          <g key={y}>
            <rect x="3.5" y={y} width="4" height="4" rx="1" opacity="0.4" />
            <rect x="8.5" y={y} width="4" height="4" rx="1" opacity="0.65" />
            <rect x="16.5" y={y} width="4" height="4" rx="1" />
          </g>
        ))}
        <rect x="13.75" y="2.5" width="1.5" height="19" rx="0.75" />
      </g>
    </svg>
  )
}
