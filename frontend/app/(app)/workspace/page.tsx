"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { SiteHeader } from "@/components/layout/SiteHeader";
import { SiteFooter } from "@/components/layout/SiteFooter";
import { Empty, ErrorBox, Loading, PageShellTitle } from "@/components/ui/States";
import { NoteItem } from "@/components/workspace/NoteEditor";
import { STATUS_LABELS } from "@/components/workspace/PaperActions";
import {
  ApiError,
  Collection,
  CollectionPaper,
  Note,
  ReadingStatus,
  SavedPaper,
  Tag,
  WorkspaceSummary,
  workspace,
} from "@/lib/api/client";

const TABS = ["saved", "collections", "notes", "tags"] as const;
type Tab = (typeof TABS)[number];

interface Data {
  summary: WorkspaceSummary;
  saved: SavedPaper[];
  collections: Collection[];
  notes: Note[];
  tags: Tag[];
}

export default function WorkspacePage() {
  const [tab, setTab] = useState<Tab>("saved");
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [openCollection, setOpenCollection] = useState<string | null>(null);
  const [members, setMembers] = useState<CollectionPaper[]>([]);
  const [name, setName] = useState("");
  const [tagFilter, setTagFilter] = useState("");

  const load = useCallback(async () => {
    const [summary, saved, collections, notes, tags] = await Promise.all([
      workspace.summary(),
      workspace.saved(),
      workspace.collections(),
      workspace.notes(),
      workspace.tags(),
    ]);
    const failed =
      summary.error ?? saved.error ?? collections.error ?? notes.error ?? tags.error;
    setError(failed);
    if (!failed && summary.data) {
      setData({
        summary: summary.data,
        saved: saved.data ?? [],
        collections: collections.data ?? [],
        notes: notes.data ?? [],
        tags: tags.data ?? [],
      });
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  async function run(action: Promise<{ error: ApiError | null }>) {
    const result = await action;
    if (result.error) {
      setError(result.error);
      return false;
    }
    await load();
    return true;
  }

  async function showCollection(collectionId: string) {
    const result = await workspace.collectionPapers(collectionId);
    setError(result.error);
    setOpenCollection(collectionId);
    setMembers(result.data ?? []);
  }

  async function create(e: React.FormEvent) {
    e.preventDefault();
    const action =
      tab === "collections"
        ? workspace.createCollection(name.trim())
        : workspace.createTag(name.trim());
    if (await run(action)) setName("");
  }

  const saved = (data?.saved ?? []).filter(
    (p) => !tagFilter || p.tags.some((t) => t.id === tagFilter)
  );

  return (
    <div className="min-h-screen flex flex-col bg-canvas">
      <SiteHeader />
      <main className="flex-1 max-w-6xl w-full mx-auto px-6 py-12">
        <PageShellTitle eyebrow="Your Library" title="Research Workspace">
          Saved papers, collections, notes, tags and reading status.
        </PageShellTitle>
        <ErrorBox error={error} />
        {!data ? (
          !error && <Loading label="Loading your workspace…" />
        ) : (
          <>
            <dl className="grid grid-cols-2 sm:grid-cols-4 gap-4 mb-8">
              {(
                [
                  ["Saved Papers", data.summary.saved_papers],
                  ["Collections", data.summary.collections],
                  ["Notes", data.summary.notes],
                  ["Reading Queue", data.summary.reading_queue],
                ] as const
              ).map(([label, value]) => (
                <div key={label} className="card text-center">
                  <dt className="eyebrow text-ash mb-2">{label}</dt>
                  <dd className="text-4xl font-light text-stone" data-testid={`count-${label}`}>
                    {value}
                  </dd>
                </div>
              ))}
            </dl>

            <div role="tablist" className="flex border-b border-hairline gap-8 text-xs mb-6">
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
                  {t}
                </button>
              ))}
            </div>

            {tab === "saved" && (
              <>
                {data.tags.length > 0 && (
                  <label className="block text-xs text-stone mb-4">
                    Filter by tag{" "}
                    <select
                      className="input-field w-auto py-1"
                      value={tagFilter}
                      onChange={(e) => setTagFilter(e.target.value)}
                    >
                      <option value="">All</option>
                      {data.tags.map((t) => (
                        <option key={t.id} value={t.id}>
                          {t.name}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                {saved.length === 0 ? (
                  <Empty title="No saved papers">
                    <Link href="/search" className="text-primary underline">
                      Search the library
                    </Link>{" "}
                    and save papers.
                  </Empty>
                ) : (
                  <ul className="card divide-y divide-hairline">
                    {saved.map((p) => (
                      <li
                        key={p.id}
                        className="py-3 flex flex-wrap items-center justify-between gap-3 text-xs"
                      >
                        <div>
                          <Link
                            href={`/papers/${p.paper_id}`}
                            className="font-medium text-ink hover:text-primary"
                          >
                            {p.paper_title}
                          </Link>
                          <p className="text-ash">
                            {p.paper_year ?? "Year unknown"}
                            {p.tags.length > 0 && ` · ${p.tags.map((t) => t.name).join(", ")}`}
                          </p>
                        </div>
                        <div className="flex items-center gap-3">
                          <select
                            aria-label={`Reading status of ${p.paper_title}`}
                            className="input-field w-auto py-1"
                            value={p.status ?? ""}
                            onChange={(e) =>
                              e.target.value &&
                              run(
                                workspace.setStatus(p.paper_id, e.target.value as ReadingStatus)
                              )
                            }
                          >
                            <option value="">Not set</option>
                            {Object.entries(STATUS_LABELS).map(([value, label]) => (
                              <option key={value} value={value}>
                                {label}
                              </option>
                            ))}
                          </select>
                          <button
                            className="text-error"
                            onClick={() => run(workspace.unsave(p.paper_id))}
                          >
                            Remove
                          </button>
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </>
            )}

            {(tab === "collections" || tab === "tags") && (
              <form onSubmit={create} className="flex gap-2 mb-4">
                <input
                  aria-label={tab === "collections" ? "Collection name" : "Tag name"}
                  className="input-field max-w-xs"
                  placeholder={tab === "collections" ? "Collection name" : "Tag name"}
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                />
                <button type="submit" disabled={!name.trim()} className="btn-primary text-xs">
                  Create
                </button>
              </form>
            )}

            {tab === "collections" &&
              (data.collections.length === 0 ? (
                <Empty title="No collections yet" />
              ) : (
                <ul className="space-y-3">
                  {data.collections.map((c) => (
                    <li key={c.id} className="card text-xs" data-testid="collection">
                      <div className="flex items-center justify-between gap-3">
                        <button
                          className="font-medium text-ink hover:text-primary"
                          onClick={() => showCollection(c.id)}
                        >
                          {c.name} ({c.paper_count})
                        </button>
                        <button
                          className="text-error"
                          onClick={() => run(workspace.deleteCollection(c.id))}
                        >
                          Delete collection
                        </button>
                      </div>
                      {openCollection === c.id && (
                        <ul className="mt-3 divide-y divide-hairline">
                          {members.length === 0 && (
                            <li className="py-2 text-ash">No papers in this collection.</li>
                          )}
                          {members.map((m) => (
                            <li key={m.paper_id} className="py-2 flex justify-between gap-3">
                              <Link href={`/papers/${m.paper_id}`} className="text-stone">
                                {m.title}
                              </Link>
                              <button
                                className="text-error"
                                onClick={async () => {
                                  await run(workspace.removeFromCollection(c.id, m.paper_id));
                                  await showCollection(c.id);
                                }}
                              >
                                Remove from collection
                              </button>
                            </li>
                          ))}
                        </ul>
                      )}
                    </li>
                  ))}
                </ul>
              ))}

            {tab === "notes" &&
              (data.notes.length === 0 ? (
                <Empty title="No notes yet">Open a paper to write one.</Empty>
              ) : (
                <ul className="space-y-3 text-xs">
                  {data.notes.map((n) => (
                    <div key={n.id}>
                      <Link href={`/papers/${n.paper_id}`} className="text-primary">
                        {n.paper_title ?? "Open paper"}
                      </Link>
                      <NoteItem note={n} onChange={load} />
                    </div>
                  ))}
                </ul>
              ))}

            {tab === "tags" &&
              (data.tags.length === 0 ? (
                <Empty title="No tags yet" />
              ) : (
                <ul className="flex flex-wrap gap-3 text-xs">
                  {data.tags.map((t) => (
                    <li key={t.id} className="border border-hairline rounded-full px-3 py-1">
                      {t.name}{" "}
                      <button
                        aria-label={`Delete tag ${t.name}`}
                        className="text-error ml-1"
                        onClick={() => run(workspace.deleteTag(t.id))}
                      >
                        ×
                      </button>
                    </li>
                  ))}
                </ul>
              ))}
          </>
        )}
      </main>
      <SiteFooter />
    </div>
  );
}
