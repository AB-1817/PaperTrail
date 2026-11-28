"use client";

import { useEffect, useState } from "react";
import { SiteHeader } from "@/components/layout/SiteHeader";
import { SiteFooter } from "@/components/layout/SiteFooter";
import { ErrorBox, Loading, PageShellTitle } from "@/components/ui/States";
import { AnswerView } from "@/components/evidence/AnswerView";
import { ApiError, askQuestion, Collection, RAGResult, SavedPaper, workspace } from "@/lib/api/client";

const MAX_SCOPE = 50;

export default function AskPage() {
  const [question, setQuestion] = useState("");
  const [scope, setScope] = useState("all");
  const [saved, setSaved] = useState<SavedPaper[]>([]);
  const [collections, setCollections] = useState<Collection[]>([]);
  const [result, setResult] = useState<RAGResult | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    Promise.all([workspace.saved(), workspace.collections()]).then(([s, c]) => {
      setError(s.error ?? c.error);
      setSaved(s.data ?? []);
      setCollections(c.data ?? []);
    });
  }, []);

  async function scopedPapers(): Promise<string[] | ApiError> {
    if (scope === "all") return [];
    let ids: string[];
    if (scope === "saved") {
      ids = saved.map((p) => p.paper_id);
    } else {
      const members = await workspace.collectionPapers(scope);
      if (members.error) return members.error;
      ids = (members.data ?? []).map((p) => p.paper_id);
    }
    if (ids.length === 0) {
      return { code: "EMPTY_SCOPE", message: "The selected scope has no papers.", request_id: "" };
    }
    return ids.slice(0, MAX_SCOPE);
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setResult(null);
    const ids = await scopedPapers();
    if (!Array.isArray(ids)) {
      setError(ids);
    } else {
      const response = await askQuestion(question.trim(), ids);
      setError(response.error);
      setResult(response.data);
    }
    setBusy(false);
  }

  return (
    <div className="min-h-screen flex flex-col bg-canvas">
      <SiteHeader />
      <main className="flex-1 max-w-6xl w-full mx-auto px-6 py-12">
        <PageShellTitle eyebrow="Research Assistant" title="Ask the Library">
          Answers are written by a language model from retrieved passages. Each sentence is checked
          against the passage it cites; check the source before relying on it.
        </PageShellTitle>
        <form onSubmit={submit} className="card space-y-3 mb-8">
          <textarea
            aria-label="Question"
            className="input-field w-full"
            rows={3}
            minLength={3}
            maxLength={1000}
            placeholder="Ask a research question"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
          />
          <div className="flex flex-wrap items-center gap-3 text-xs text-stone">
            <label className="flex items-center gap-2">
              Search in
              <select
                className="input-field w-auto py-1"
                value={scope}
                onChange={(e) => setScope(e.target.value)}
              >
                <option value="all">The whole library</option>
                <option value="saved">My saved papers ({saved.length})</option>
                {collections.map((c) => (
                  <option key={c.id} value={c.id}>
                    Collection: {c.name} ({c.paper_count})
                  </option>
                ))}
              </select>
            </label>
            <button
              type="submit"
              disabled={busy || question.trim().length < 3}
              className="btn-primary text-xs px-5 py-2"
            >
              Ask
            </button>
          </div>
        </form>
        <ErrorBox error={error} />
        {busy && <Loading label="Retrieving passages and checking the answer. This can take a minute…" />}
        {result && <AnswerView result={result} />}
      </main>
      <SiteFooter />
    </div>
  );
}
