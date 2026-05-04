import { cn } from '@/lib/utils';

interface SkeletonProps extends React.HTMLAttributes<HTMLDivElement> {}

function Skeleton({ className, ...props }: SkeletonProps) {
  return (
    <div
      className={cn('rounded-md bg-muted shimmer relative overflow-hidden', className)}
      {...props}
    />
  );
}

export { Skeleton };
