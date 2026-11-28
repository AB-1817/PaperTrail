"use client";

import { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { SiteHeader } from "@/components/layout/SiteHeader";
import { SiteFooter } from "@/components/layout/SiteFooter";
import { ErrorBox, Loading } from "@/components/ui/States";
import { AnswerView } from "@/components/evidence/AnswerView";
import { PaperActions } from "@/components/workspace/PaperActions";
import {
  accessToken,
  ApiError,
  askQuestion,
  getPaper,
  getPaperReferences,
  Paper,
  PaperReference,
  RAGResult,
  recommendations,
} from "@/lib/api/client";

const SUGGESTED_QUESTIONS = [
  "What methodology does this paper use?",
  "What are the key findings?",
  "What are the limitations?",
  "What datasets were used?",
];

export default function PaperDetailPage() {
  const params = useParams();
  const raw = params?.id;
  const requested = decodeURIComponent(Array.isArray(raw) ? raw.join("/") : (raw ?? ""));

  const [paper, setPaper] = useState<Paper | null>(null);
  const [references, setReferences] = useState<PaperReference[]>([]);
  const [error, setError] = useState<ApiError | null>(null);
  const [signedIn, setSignedIn] = useState<boolean | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<RAGResult | null>(null);
  const [answerError, setAnswerError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!requested) return;
    async function load() {
      const response = await getPaper(requested);
      setError(response.error);
      if (!response.data) return;
      setPaper(response.data);
      const [refs, token] = await Promise.all([
        getPaperReferences(response.data.id),
        accessToken(),
      ]);
      setReferences(refs.data ?? []);
      setSignedIn(token !== null);
      if (token) recommendations.event(response.data.id, "view");
    }
    load();
  }, [requested]);

  async function ask(e: React.FormEvent) {
    e.preventDefault();
    if (!paper) return;
    setBusy(true);
    setAnswer(null);
    setAnswerError(null);
    const response = await askQuestion(question.trim(), [paper.id]);
    setAnswerError(response.error);
    setAnswer(response.data);
    setBusy(false);
  }

  return (
    <div className="min-h-screen flex flex-col bg-canvas">
      <SiteHeader />
      <main className="flex-1 max-w-5xl w-full mx-auto px-6 py-10">
        <Link href="/search" className="text-xs text-ash hover:text-stone inline-block mb-8">
          ← Back to Search
        </Link>
        <ErrorBox error={error} />
        {!paper ? (
          !error && <Loading label="Loading paper…" />
        ) : (
          <div className="space-y-6">
            <article className="card">
              <div className="flex items-start justify-between gap-4">
                <h1 className="text-3xl font-light text-ink leading-snug">{paper.title}</h1>
                {paper.open_access && (
                  <span className="eyebrow text-[9px] px-2.5 py-1 rounded-full border border-sage-pale text-olive whitespace-nowrap">
                    Open Access
                  </span>
                )}
              </div>
              <p className="mt-3 text-sm text-ash">
                {paper.authors?.map((a) => a.name).join(", ") || "Unknown authors"}
              </p>
              <p className="text-sm text-ash">
                {paper.year ?? "Year unknown"} · {paper.venue || "Venue unknown"}
              </p>
              {paper.doi && (
                <p className="mt-2 text-xs font-mono text-mute">
                  DOI:{" "}
                  <a
                    href={`https://doi.org/${paper.doi}`}
                    target="_blank"
                    rel="noreferrer"
                    className="text-primary hover:underline"
                  >
                    {paper.doi}
                  </a>
                </p>
              )}
              <div className="mt-6 pt-5 border-t border-hairline flex flex-wrap gap-3">
                <Link href={`/graph?seed=${paper.id}`} className="btn-outline text-xs px-4 py-2">
                  Explore Citation Graph
                </Link>
                {paper.oa_url && (
                  <a
                    href={paper.oa_url}
                    target="_blank"
                    rel="noreferrer"
                    className="btn-primary text-xs px-4 py-2"
                  >
                    Open-access copy
                  </a>
                )}
              </div>
            </article>

            <section className="card">
              <h2 className="eyebrow text-ash mb-4">Abstract</h2>
              {paper.abstract ? (
                <>
                  <p className={`text-sm text-stone leading-relaxed ${expanded ? "" : "line-clamp-4"}`}>
                    {paper.abstract}
                  </p>
                  <button
                    onClick={() => setExpanded((v) => !v)}
                    className="text-xs text-primary mt-2 hover:underline"
                  >
                    {expanded ? "Show less" : "Show more"}
                  </button>
                </>
              ) : (
                <p className="text-sm text-stone">The source provided no abstract.</p>
              )}
            </section>

            <section className="card" aria-label="Organize">
              <h2 className="eyebrow text-ash mb-4">Your library</h2>
              {signedIn ? (
                <PaperActions paperId={paper.id} />
              ) : (
                signedIn === false && (
                  <p className="text-xs text-stone">
                    <Link href="/login" className="text-primary underline">
                      Sign in
                    </Link>{" "}
                    to save this paper, add notes or ask questions.
                  </p>
                )
              )}
            </section>

            {signedIn && (
              <section id="rag" className="card space-y-3">
                <h2 className="eyebrow text-ash">Ask about this paper</h2>
                <p className="text-xs text-mute">
                  Uses the full text if a document has been processed, otherwise the abstract.
                </p>
                <div className="flex flex-wrap gap-2">
                  {SUGGESTED_QUESTIONS.map((q) => (
                    <button
                      key={q}
                      type="button"
                      onClick={() => setQuestion(q)}
                      className="text-[11px] px-3 py-1 rounded-full border border-hairline text-stone"
                    >
                      {q}
                    </button>
                  ))}
                </div>
                <form onSubmit={ask} className="space-y-3">
                  <textarea
                    aria-label="Question about this paper"
                    className="input-field w-full"
                    rows={3}
                    maxLength={1000}
                    value={question}
                    onChange={(e) => setQuestion(e.target.value)}
                  />
                  <button
                    type="submit"
                    disabled={busy || question.trim().length < 3}
                    className="btn-primary text-xs px-4 py-2"
                  >
                    {busy ? "Checking the answer…" : "Ask"}
                  </button>
                </form>
                <ErrorBox error={answerError} />
                {answer && <AnswerView result={answer} />}
              </section>
            )}

            <section className="card">
              <h2 className="eyebrow text-ash mb-4">References ({references.length})</h2>
              {references.length === 0 ? (
                <p className="text-xs text-mute italic">No references are recorded for this paper.</p>
              ) : (
                <ul className="divide-y divide-hairline">
                  {references.map((ref) => (
                    <li key={ref.id} className="py-3 text-xs">
                      {ref.cited_paper_id ? (
                        <Link href={`/papers/${ref.cited_paper_id}`} className="font-medium text-ink">
                          {ref.cited_title}
                        </Link>
                      ) : (
                        <span className="text-stone">
                          {ref.doi_fallback ?? "A work not yet in the library"}
                        </span>
                      )}
                      {ref.cited_year && <span className="text-ash ml-2">{ref.cited_year}</span>}
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>
        )}
      </main>
      <SiteFooter />
    </div>
  );
}
