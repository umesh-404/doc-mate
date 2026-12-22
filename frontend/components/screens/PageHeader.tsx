export function PageHeader({
  title,
  description,
  actions,
  meta,
}: {
  title: React.ReactNode;
  description?: React.ReactNode;
  actions?: React.ReactNode;
  meta?: React.ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3 border-b border-line pb-4">
      <div className="min-w-0">
        {meta ? <p className="mb-1 text-label text-ink-3">{meta}</p> : null}
        <h1 className="text-h1 text-ink">{title}</h1>
        {description ? <p className="mt-1 max-w-prose text-dense text-ink-2">{description}</p> : null}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </div>
  );
}

export function Page({ children, wide = false }: { children: React.ReactNode; wide?: boolean }) {
  return (
    <div className={`mx-auto flex flex-col gap-5 px-4 py-5 sm:px-6 ${wide ? "max-w-[90rem]" : "max-w-6xl"}`}>{children}</div>
  );
}
