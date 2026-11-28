"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { SiteHeader } from "@/components/layout/SiteHeader";
import { SiteFooter } from "@/components/layout/SiteFooter";
import { Empty, ErrorBox, Loading, PageShellTitle } from "@/components/ui/States";
import {
  ApiError,
  Recommendation,
  recommendations,
  ResponseMeta,
  workspace,
} from "@/lib/api/client";

export default function RecommendationsPage() {
  const [items, setItems] = useState<Recommendation[] | null>(null);
  const [meta, setMeta] = useState<ResponseMeta | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  const load = useCallback(async () => {
    const response = await recommendations.personalized();
    setError(response.error);
    setMeta(response.meta);
    setItems(response.data);
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  async function act(paperId: string, kind: "save" | "dismiss") {
    if (kind === "save") {
      const saved = await workspace.save(paperId);
      if (saved.error) return setError(saved.error);
    }
    const event = await recommendations.event(paperId, kind);
    if (event.error) return setError(event.error);
    // Saved and dismissed papers are no longer recommended.
    setItems((current) => current?.filter((i) => i.paper_id !== paperId) ?? null);
  }

  return (
    <div className="min-h-screen flex flex-col bg-canvas">
      <SiteHeader />
      <main className="flex-1 max-w-5xl w-full mx-auto px-6 py-12">
        <PageShellTitle eyebrow="Discovery" title="Recommendations">
          Ranked from your saved papers, citation links, topics and publication year.
        </PageShellTitle>
        <ErrorBox error={error} />
        {meta?.message && (
          <p role="status" className="card text-xs text-stone mb-5">
            {meta.message}
          </p>
        )}
        {items === null ? (
          !error && <Loading label="Loading recommendations…" />
        ) : items.length === 0 ? (
          <Empty title="Nothing to recommend yet">
            Save papers from <Link href="/search">search</Link> to get recommendations.
          </Empty>
        ) : (
          <ul className="space-y-3">
            {items.map((item) => (
              <li key={item.paper_id} className="card text-xs" data-testid="recommendation">
                <div className="flex flex-wrap justify-between gap-3">
                  <Link
                    href={`/papers/${item.paper_id}`}
                    onClick={() => recommendations.event(item.paper_id, "click")}
                    className="text-base font-medium text-ink hover:text-primary"
                  >
                    {item.title}
                  </Link>
                  <span className="font-mono text-ash">score {item.score.toFixed(2)}</span>
                </div>
                <p className="text-ash mt-1">
                  {[item.year, item.venue].filter(Boolean).join(" · ")}
                </p>
                <ul className="mt-3 list-disc pl-4 text-stone" data-testid="explanation">
                  {item.explanation.details.map((detail) => (
                    <li key={detail}>{detail}</li>
                  ))}
                </ul>
                <div className="mt-3 flex gap-3">
                  <button
                    className="btn-outline text-xs px-3 py-1"
                    onClick={() => act(item.paper_id, "save")}
                  >
                    Save
                  </button>
                  <button className="text-ash" onClick={() => act(item.paper_id, "dismiss")}>
                    Not interested
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </main>
      <SiteFooter />
    </div>
  );
}
