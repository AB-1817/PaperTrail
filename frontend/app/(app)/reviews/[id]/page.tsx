"use client";

import { use, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { SiteHeader } from "@/components/layout/SiteHeader";
import { SiteFooter } from "@/components/layout/SiteFooter";
import { Empty, ErrorBox, Loading } from "@/components/ui/States";
import { ClaimList, fromStored } from "@/components/evidence/ClaimList";
import {
  ApiError,
  MATRIX_FIELDS,
  MatrixRow,
  Review,
  ReviewPaper,
  reviews as api,
  ReviewSection,
  SavedPaper,
  workspace,
} from "@/lib/api/client";

const SECTIONS = [
  "overview",
  "themes",
  "methodologies",
  "findings",
  "similarities",
  "contradictions",
  "limitations",
  "gaps",
  "future_directions",
];
const TABS = ["sections", "papers", "matrix"] as const;
const label = (value: string) => value.replace(/_/g, " ");

export default function ReviewDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const [review, setReview] = useState<Review | null>(null);
  const [papers, setPapers] = useState<ReviewPaper[]>([]);
  const [sections, setSections] = useState<ReviewSection[]>([]);
  const [matrix, setMatrix] = useState<MatrixRow[]>([]);
  const [saved, setSaved] = useState<SavedPaper[]>([]);
  const [tab, setTab] = useState<(typeof TABS)[number]>("sections");
  const [generating, setGenerating] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  const load = useCallback(async () => {
    const detail = await api.get(id);
    if (detail.error) return setError(detail.error);
    const [p, s, m, w] = await Promise.all([
      api.papers(id),
      api.sections(id),
      api.matrix(id),
      workspace.saved(),
    ]);
    setError(p.error ?? s.error ?? m.error ?? w.error);
    setReview(detail.data);
    setPapers(p.data ?? []);
    setSections(s.data ?? []);
    setMatrix(m.data ?? []);
    setSaved(w.data ?? []);
  }, [id]);

  useEffect(() => {
    load();
  }, [load]);

  async function run(action: Promise<{ error: ApiError | null }>) {
    const result = await action;
    await load();
    if (result.error) setError(result.error);
  }

  async function generate(section: string) {
    setGenerating(section);
    await run(api.generate(id, section));
    setGenerating(null);
  }

  async function download() {
    const response = await api.exportMarkdown(id);
    if (response.error || response.data === null) return setError(response.error);
    const url = URL.createObjectURL(new Blob([response.data], { type: "text/markdown" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `literature_review_${id}.md`;
    link.click();
    URL.revokeObjectURL(url);
  }

  const available = saved.filter((s) => !papers.some((p) => p.id === s.paper_id));

  return (
    <div className="min-h-screen flex flex-col bg-canvas">
      <SiteHeader />
      <main className="flex-1 max-w-6xl w-full mx-auto px-6 py-10">
        <Link href="/reviews" className="text-xs text-ash hover:text-stone inline-block mb-6">
          ← Back to projects
        </Link>
        <ErrorBox error={error} />
        {!review ? (
          !error && <Loading label="Loading review…" />
        ) : (
          <>
            <div className="border-b border-hairline pb-6 mb-8 flex flex-wrap justify-between gap-4">
              <div>
                <h1 className="text-3xl font-light text-ink">{review.title}</h1>
                {review.description && (
                  <p className="text-xs text-ash mt-2">{review.description}</p>
                )}
              </div>
              <button onClick={download} className="btn-outline text-xs px-4 py-2 self-start">
                Export Markdown
              </button>
            </div>

            <div role="tablist" className="flex border-b border-hairline gap-8 text-xs mb-8">
              {TABS.map((t) => (
                <button
                  key={t}
                  role="tab"
                  aria-selected={tab === t}
                  onClick={() => setTab(t)}
                  className={`pb-3 border-b-2 capitalize ${
                    tab === t ? "border-primary text-primary" : "border-transparent text-ash"
                  }`}
                >
                  {t === "papers" ? `Papers (${papers.length})` : t}
                </button>
              ))}
            </div>

            {tab === "sections" && (
              <div className="space-y-5">
                {papers.length < 2 && (
                  <p role="status" className="card text-xs text-stone">
                    Add at least 2 papers to generate a section.
                  </p>
                )}
                {SECTIONS.map((type) => {
                  const section = sections.find((s) => s.section_type === type);
                  return (
                    <section key={type} className="card" data-testid={`section-${type}`}>
                      <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
                        <div className="flex flex-wrap items-center gap-3">
                          <h2 className="eyebrow text-stone">{label(type)}</h2>
                          {section?.is_abstract_only && (
                            <span className="text-[10px] border border-hairline rounded-full px-2 py-0.5">
                              Abstracts only
                            </span>
                          )}
                          {section && section.grounded_claim_fraction !== null && (
                            <span className="text-[10px] text-ash">
                              {Math.round(section.grounded_claim_fraction * 100)}% of claims verified
                            </span>
                          )}
                        </div>
                        <button
                          onClick={() => generate(type)}
                          disabled={generating !== null || papers.length < 2}
                          aria-label={`${section ? "Regenerate" : "Generate"} ${label(type)}`}
                          className="btn-outline text-xs px-4 py-1.5 disabled:opacity-40"
                        >
                          {generating === type
                            ? "Generating…"
                            : section
                              ? "Regenerate"
                              : "Generate"}
                        </button>
                      </div>
                      {!section ? (
                        <p className="text-xs text-mute italic">Not generated yet.</p>
                      ) : section.claims.length > 0 ? (
                        <ClaimList
                          claims={section.claims.map((c) => ({
                            text: c.text,
                            grounded: c.grounded,
                            citations: c.citations.map(fromStored),
                          }))}
                        />
                      ) : (
                        <p className="text-sm text-stone">{section.content}</p>
                      )}
                    </section>
                  );
                })}
              </div>
            )}

            {tab === "papers" && (
              <div className="space-y-4">
                <label className="block text-xs text-stone">
                  Add one of your saved papers{" "}
                  <select
                    className="input-field w-auto py-1"
                    value=""
                    onChange={(e) => e.target.value && run(api.addPaper(id, e.target.value))}
                  >
                    <option value="">Choose…</option>
                    {available.map((p) => (
                      <option key={p.paper_id} value={p.paper_id}>
                        {p.paper_title}
                      </option>
                    ))}
                  </select>
                </label>
                {papers.length === 0 ? (
                  <Empty title="No papers in this review">
                    Save papers from search, then add them here.
                  </Empty>
                ) : (
                  <ul className="card divide-y divide-hairline">
                    {papers.map((p) => (
                      <li key={p.id} className="py-3 flex justify-between gap-3 text-xs">
                        <div>
                          <Link href={`/papers/${p.id}`} className="font-medium text-ink">
                            {p.title}
                          </Link>
                          <p className="text-ash">
                            {[p.year, p.venue].filter(Boolean).join(" · ")}
                          </p>
                        </div>
                        <button className="text-error" onClick={() => run(api.removePaper(id, p.id))}>
                          Remove
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}

            {tab === "matrix" &&
              (matrix.length === 0 ? (
                <Empty title="Add papers to build the comparison matrix" />
              ) : (
                <div className="card overflow-x-auto">
                  <p className="text-xs text-ash mb-3">
                    Cells are copied from the paper. Nothing is summarized or inferred.
                  </p>
                  <table className="text-xs min-w-[60rem]">
                    <thead>
                      <tr className="text-left text-stone">
                        <th className="p-2">Paper</th>
                        {MATRIX_FIELDS.map((f) => (
                          <th key={f} className="p-2 capitalize">
                            {label(f)}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {matrix.map((row) => (
                        <tr key={row.paper_id} className="border-t border-hairline align-top">
                          <th scope="row" className="p-2 font-medium text-ink text-left">
                            {row.title}
                          </th>
                          {MATRIX_FIELDS.map((f) => {
                            const cell = row[f];
                            return (
                              <td key={f} className="p-2 text-stone">
                                {cell.source ? `“${cell.value}”` : (
                                  <span className="text-mute italic">{cell.value}</span>
                                )}
                                {cell.source && (
                                  <span className="block text-ash mt-1">
                                    {cell.source.section}
                                    {cell.source.page_number
                                      ? `, page ${cell.source.page_number}`
                                      : ""}
                                  </span>
                                )}
                              </td>
                            );
                          })}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ))}
          </>
        )}
      </main>
      <SiteFooter />
    </div>
  );
}
