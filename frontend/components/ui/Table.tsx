import { cn } from "@/lib/utils";

/**
 * Dense ledger table: hairline row dividers only, sticky header, tabular
 * numerals and right alignment for numeric columns. Wrap it in a container
 * query so narrow containers switch to stacked rows (see `stackBelow`).
 */
export function Table({
  className,
  children,
  caption,
  ...rest
}: React.TableHTMLAttributes<HTMLTableElement> & { caption?: React.ReactNode }) {
  return (
    <table className={cn("w-full border-collapse text-left text-dense", className)} {...rest}>
      {caption ? <caption className="sr-only">{caption}</caption> : null}
      {children}
    </table>
  );
}

export function THead({ className, ...rest }: React.HTMLAttributes<HTMLTableSectionElement>) {
  return <thead className={cn("sticky top-0 z-[1] bg-sunken text-label text-ink-2", className)} {...rest} />;
}

export function TBody(props: React.HTMLAttributes<HTMLTableSectionElement>) {
  return <tbody {...props} />;
}

export function TR({ className, ...rest }: React.HTMLAttributes<HTMLTableRowElement>) {
  return <tr className={cn("border-b border-line last:border-b-0", className)} {...rest} />;
}

export function TH({
  className,
  numeric,
  ...rest
}: React.ThHTMLAttributes<HTMLTableCellElement> & { numeric?: boolean }) {
  return (
    <th
      scope="col"
      className={cn("h-9 px-3 font-medium whitespace-nowrap", numeric && "text-right", className)}
      {...rest}
    />
  );
}

export function TD({
  className,
  numeric,
  ...rest
}: React.TdHTMLAttributes<HTMLTableCellElement> & { numeric?: boolean }) {
  return (
    <td
      className={cn("h-row px-3 py-2 align-middle text-ink", numeric && "tabular text-right font-mono text-data", className)}
      {...rest}
    />
  );
}
