"use client";

import { Suspense, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { SiteHeader } from "@/components/layout/SiteHeader";
import { SiteFooter } from "@/components/layout/SiteFooter";
import { Empty, ErrorBox, Loading, PageShellTitle } from "@/components/ui/States";
import { ForceGraph } from "@/components/graph/ForceGraph";
import { ApiError, graph, GraphData } from "@/lib/api/client";

function GraphContent() {
  const seed = useSearchParams().get("seed") || "";
  const [data, setData] = useState<GraphData | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [loading, setLoading] = useState(false);
  const [topics, setTopics] = useState<{ topic: string; count: number }[]>([]);
  const [filters, setFilters] = useState({ year_from: "", year_to: "", topic: "" });
  const [applied, setApplied] = useState("");

  useEffect(() => {
    graph.topics().then((r) => setTopics(r.data ?? []));
  }, []);

  const load = useCallback(async () => {
    if (!seed) return;
    setLoading(true);
    const response = await graph.seed(seed, applied);
    setError(response.error);
    setData(response.data);
    setSelected(response.data?.seed ?? null);
    setLoading(false);
  }, [seed, applied]);

  useEffect(() => {
    load();
  }, [load]);

  function apply(e: React.FormEvent) {
    e.preventDefault();
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([key, value]) => value && params.set(key, value));
    setApplied(params.toString());
  }

  async function expand(nodeId: string) {
    if (!data) return;
    const response = await graph.expand(
      nodeId,
      data.nodes.map((n) => n.id),
      applied
    );
    if (response.error || !response.data) return setError(response.error);
    const added = response.data;
    const key = (e: { source: string; target: string; type: string }) =>
      `${e.source}|${e.target}|${e.type}`;
    const known = new Set(data.edges.map(key));
    setData({
      ...data,
      nodes: [...data.nodes, ...added.nodes.filter((n) => !data.nodes.some((m) => m.id === n.id))],
      edges: [...data.edges, ...added.edges.filter((e) => !known.has(key(e)))],
    });
  }

  if (!seed) {
    return (
      <Empty title="No paper selected">
        Open a paper from <Link href="/search">search</Link> and choose “Explore Citation Graph”.
      </Empty>
    );
  }
  const node = data?.nodes.find((n) => n.id === selected);

  return (
    <>
      <form onSubmit={apply} className="flex flex-wrap items-end gap-3 mb-4 text-xs text-stone">
        {(["year_from", "year_to"] as const).map((name) => (
          <label key={name}>
            {name === "year_from" ? "From year" : "To year"}
            <input
              type="number"
              min={1000}
              max={2100}
              className="input-field w-28 mt-1"
              value={filters[name]}
              onChange={(e) => setFilters({ ...filters, [name]: e.target.value })}
            />
          </label>
        ))}
        <label>
          Topic
          <select
            className="input-field mt-1"
            value={filters.topic}
            onChange={(e) => setFilters({ ...filters, topic: e.target.value })}
          >
            <option value="">Any</option>
            {topics.map((t) => (
              <option key={t.topic} value={t.topic}>
                {t.topic} ({t.count})
              </option>
            ))}
          </select>
        </label>
        <button type="submit" className="btn-outline text-xs px-4 py-2">
          Apply filters
        </button>
      </form>
      <ErrorBox error={error} />
      {loading && <Loading label="Loading citation graph…" />}
      {data && !loading && (
        <div className="card">
          <p className="text-xs text-ash mb-3" data-testid="graph-counts">
            Cites {data.counts.cites} and is cited by {data.counts.cited_by} papers in the library.{" "}
            {data.counts.references_outside_library} further references point outside it.
          </p>
          {data.isolated && (
            <p role="status" className="text-xs text-stone mb-3">
              No citation links to other papers in the library match these filters.
            </p>
          )}
          <ForceGraph nodes={data.nodes} edges={data.edges} selected={selected} onSelect={setSelected} />
          <p className="text-[11px] text-ash">
            Blue: selected paper · green: open access · grey: other papers · gold: topics. Arrows
            point from the citing paper to the cited one.
          </p>
          {node && (
            <div className="mt-4 pt-4 border-t border-hairline flex flex-wrap justify-between gap-3">
              <div>
                <h3 className="text-sm font-medium text-ink">{node.title}</h3>
                <p className="text-xs text-ash">
                  {node.type === "topic" ? "Topic" : (node.year ?? "Year unknown")}
                </p>
              </div>
              {node.type === "paper" && (
                <div className="flex gap-3">
                  <button className="btn-outline text-xs px-4 py-2" onClick={() => expand(node.id)}>
                    Expand
                  </button>
                  <Link href={`/papers/${node.id}`} className="btn-primary text-xs px-4 py-2">
                    Open paper
                  </Link>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </>
  );
}

export default function GraphPage() {
  return (
    <div className="min-h-screen flex flex-col bg-canvas">
      <SiteHeader />
      <main className="flex-1 max-w-6xl w-full mx-auto px-6 py-12">
        <PageShellTitle eyebrow="Network Explorer" title="Citation Graph">
          Citation links and shared topics among the papers in the library.
        </PageShellTitle>
        <Suspense fallback={<Loading label="Loading graph…" />}>
          <GraphContent />
        </Suspense>
      </main>
      <SiteFooter />
    </div>
  );
}
