import { cn } from "@/lib/utils";

export function Kbd({ children, className }: { children: React.ReactNode; className?: string }) {
  return (
    <kbd
      className={cn(
        "inline-flex h-5 min-w-5 items-center justify-center rounded-[4px] border border-control border-b-2 bg-surface px-1 font-mono text-micro text-ink-2",
        className,
      )}
    >
      {children}
    </kbd>
  );
}
