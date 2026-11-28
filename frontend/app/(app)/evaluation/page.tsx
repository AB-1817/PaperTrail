"use client";

import { useEffect, useState } from "react";
import { SiteHeader } from "@/components/layout/SiteHeader";
import { SiteFooter } from "@/components/layout/SiteFooter";
import { Empty, ErrorBox, Loading, PageShellTitle } from "@/components/ui/States";
import { ApiError, evaluation, Experiment, MetricResult, RagSummary } from "@/lib/api/client";

function Summary({ title, values }: { title: string; values: RagSummary["human"] }) {
  return (
    <div className="card">
      <h3 className="text-sm font-medium text-ink mb-3">{title}</h3>
      <dl className="grid grid-cols-2 gap-1 text-xs">
        {Object.entries(values).map(([key, value]) => (
          <div key={key} className="contents">
            <dt className="text-stone">{key.replace(/_/g, " ")}</dt>
            <dd className="font-mono text-ink">{value === null ? "not measured" : value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

export default function EvaluationPage() {
  const [experiments, setExperiments] = useState<Experiment[] | null>(null);
  const [selected, setSelected] = useState<Experiment | null>(null);
  const [results, setResults] = useState<MetricResult[] | null>(null);
  const [summary, setSummary] = useState<RagSummary | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  useEffect(() => {
    Promise.all([evaluation.experiments(), evaluation.ragSummary()]).then(([e, s]) => {
      setError(e.error ?? s.error);
      setExperiments(e.data);
      setSelected(e.data?.[0] ?? null);
      setSummary(s.data);
    });
  }, []);

  useEffect(() => {
    if (!selected) return;
    setResults(null);
    evaluation.results(selected.id).then((response) => {
      setError(response.error);
      setResults(response.data ?? []);
    });
  }, [selected]);

  return (
    <div className="min-h-screen flex flex-col bg-canvas">
      <SiteHeader />
      <main className="flex-1 max-w-6xl w-full mx-auto px-6 py-12">
        <PageShellTitle eyebrow="Measurement" title="Evaluation Lab">
          Retrieval metrics computed from stored relevance judgments. Each run records the models
          and index it used; the judgments’ source decides what the numbers mean.
        </PageShellTitle>
        <ErrorBox error={error} />
        {experiments === null ? (
          !error && <Loading label="Loading experiments…" />
        ) : experiments.length === 0 ? (
          <Empty title="No evaluation runs recorded yet">
            Run <code>python -m app.evaluation.benchmark</code> against a separate database.
          </Empty>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
            <ul className="space-y-2">
              {experiments.map((e) => (
                <li key={e.id}>
                  <button
                    onClick={() => setSelected(e)}
                    aria-pressed={selected?.id === e.id}
                    className={`card text-xs w-full text-left ${
                      selected?.id === e.id ? "border-primary" : ""
                    }`}
                  >
                    <span className="font-medium text-ink block">{e.name}</span>
                    <span className="text-ash">
                      {e.strategy} · {e.status}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
            {selected && (
              <div className="md:col-span-2 card">
                <p className="text-xs text-ash mb-4 break-words">
                  Embedding {selected.embedding_model}
                  {selected.reranker_model ? ` · reranker ${selected.reranker_model}` : ""}
                  {selected.index_version ? ` · index ${selected.index_version}` : ""}
                </p>
                {results === null ? (
                  <Loading label="Loading results…" />
                ) : results.length === 0 ? (
                  <p className="text-xs text-mute italic">
                    Pending: this experiment has no results.
                  </p>
                ) : (
                  <table className="text-xs w-full">
                    <thead>
                      <tr className="text-left text-stone">
                        <th className="py-2">Metric</th>
                        <th className="py-2">Value</th>
                      </tr>
                    </thead>
                    <tbody>
                      {[...results]
                        .sort((a, b) => a.metric.localeCompare(b.metric, "en", { numeric: true }))
                        .map((r) => (
                          <tr key={r.metric} className="border-t border-hairline">
                            <td className="py-2 text-stone">{r.metric}</td>
                            <td className="py-2 font-mono text-ink" data-testid="metric-value">
                              {r.value}
                            </td>
                          </tr>
                        ))}
                    </tbody>
                  </table>
                )}
              </div>
            )}
          </div>
        )}
        {summary && (
          <section className="mt-10 grid md:grid-cols-2 gap-6" aria-label="Answer quality">
            <Summary title="Answers: automated checks" values={summary.automated} />
            <Summary title="Answers: human judgments" values={summary.human} />
          </section>
        )}
      </main>
      <SiteFooter />
    </div>
  );
}
