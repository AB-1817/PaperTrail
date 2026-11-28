import Link from "next/link";
import type { ApiError } from "@/lib/api/client";

export function Loading({ label }: { label: string }) {
  return (
    <p role="status" className="text-center py-16 text-xs text-ash">
      {label}
    </p>
  );
}

export function ErrorBox({ error }: { error: ApiError | null }) {
  if (!error) return null;
  return (
    <div
      role="alert"
      className="p-4 mb-6 text-xs bg-surface border border-error/30 text-error rounded-lg"
    >
      {error.message}
      {error.code === "NOT_SIGNED_IN" && (
        <Link href="/login" className="ml-2 underline">
          Sign in
        </Link>
      )}
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: React.ReactNode }) {
  return (
    <div className="card text-center py-12">
      <h3 className="text-sm font-medium text-ink mb-1">{title}</h3>
      {children && <div className="text-xs text-ash mt-1">{children}</div>}
    </div>
  );
}

export function PageShellTitle({
  eyebrow,
  title,
  children,
}: {
  eyebrow: string;
  title: string;
  children: React.ReactNode;
}) {
  return (
    <div className="border-b border-hairline pb-6 mb-8">
      <p className="eyebrow text-ash mb-2">{eyebrow}</p>
      <h1 className="text-4xl font-light text-ink">{title}</h1>
      <p className="text-sm text-ash mt-2">{children}</p>
    </div>
  );
}
