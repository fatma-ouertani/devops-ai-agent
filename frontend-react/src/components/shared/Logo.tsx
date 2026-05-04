import { cn } from '@/lib/utils';

interface LogoProps {
  className?: string;
}

/** Logo complet AIDA — Direction C : delta géométrique + wordmark */
export function Logo({ className }: LogoProps) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 200 48"
      fill="none"
      className={cn('h-8 w-auto', className)}
      aria-label="AIDA"
      role="img"
    >
      <path d="M 24 43 L 40 9" stroke="#5B6AF5" strokeWidth="3.5" strokeLinecap="round" />
      <path d="M 40 9 L 56 43" stroke="#5B6AF5" strokeWidth="3.5" strokeLinecap="round" />
      <line
        x1="30.5"
        y1="30"
        x2="49.5"
        y2="30"
        stroke="#5B6AF5"
        strokeWidth="3.5"
        strokeLinecap="round"
      />
      {/* Nœud agent à l'apex */}
      <circle cx="40" cy="9" r="4.5" fill="#5B6AF5" />
      <circle cx="40" cy="9" r="2.5" fill="white" opacity="0.85" />
      {/* Wordmark IDA — currentColor s'adapte au thème */}
      <text
        x="68"
        y="39"
        fontFamily="Inter, -apple-system, system-ui, sans-serif"
        fontWeight="700"
        fontSize="27"
        letterSpacing="-1"
        fill="currentColor"
      >
        IDA
      </text>
    </svg>
  );
}

/** Icône mark AIDA — pour sidebar collapsed / favicon */
export function LogoMark({ className }: LogoProps) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 32 32"
      fill="none"
      className={cn('h-8 w-8', className)}
      aria-label="AIDA"
      role="img"
    >
      <path d="M 6 28 L 16 6" stroke="#5B6AF5" strokeWidth="2.5" strokeLinecap="round" />
      <path d="M 16 6 L 26 28" stroke="#5B6AF5" strokeWidth="2.5" strokeLinecap="round" />
      <line
        x1="10.5"
        y1="20.5"
        x2="21.5"
        y2="20.5"
        stroke="#5B6AF5"
        strokeWidth="2.5"
        strokeLinecap="round"
      />
      <circle cx="16" cy="6" r="3" fill="#5B6AF5" />
      <circle cx="16" cy="6" r="1.5" fill="white" opacity="0.85" />
    </svg>
  );
}
