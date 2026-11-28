"use client";

import { useCallback, useEffect, useState } from "react";
import {
  ApiError,
  Collection,
  PaperState,
  ReadingStatus,
  Tag,
  workspace,
} from "@/lib/api/client";
import { ErrorBox } from "@/components/ui/States";
import { NoteEditor } from "@/components/workspace/NoteEditor";

export const STATUS_LABELS: Record<ReadingStatus, string> = {
  to_read: "To read",
  reading: "Reading",
  read: "Read",
  archived: "Archived",
};

/** Save a paper and organize it: reading status, collections, tags and notes. */
export function PaperActions({ paperId }: { paperId: string }) {
  const [state, setState] = useState<PaperState | null>(null);
  const [collections, setCollections] = useState<Collection[]>([]);
  const [tags, setTags] = useState<Tag[]>([]);
  const [error, setError] = useState<ApiError | null>(null);
  const [newCollection, setNewCollection] = useState("");
  const [newTag, setNewTag] = useState("");

  const load = useCallback(async () => {
    const [s, c, t] = await Promise.all([
      workspace.paperState(paperId),
      workspace.collections(),
      workspace.tags(),
    ]);
    setError(s.error ?? c.error ?? t.error);
    setState(s.data);
    setCollections(c.data ?? []);
    setTags(t.data ?? []);
  }, [paperId]);

  useEffect(() => {
    load();
  }, [load]);

  async function run(action: Promise<{ error: ApiError | null }>) {
    const result = await action;
    if (result.error) {
      setError(result.error);
      return;
    }
    await load();
  }

  async function createAndAdd(e: React.FormEvent) {
    e.preventDefault();
    const created = await workspace.createCollection(newCollection.trim());
    if (created.error || !created.data) {
      setError(created.error);
      return;
    }
    setNewCollection("");
    await run(workspace.addToCollection(created.data.id, paperId));
  }

  async function createTag(e: React.FormEvent) {
    e.preventDefault();
    const created = await workspace.createTag(newTag.trim());
    if (created.error || !created.data) {
      setError(created.error);
      return;
    }
    setNewTag("");
    await run(workspace.tagPaper(paperId, created.data.id));
  }

  if (!state) {
    return error ? <ErrorBox error={error} /> : <p className="text-xs text-ash">Loading…</p>;
  }

  return (
    <div className="space-y-4 text-xs" data-testid="paper-actions">
      <ErrorBox error={error} />
      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          className={state.saved ? "btn-outline text-xs px-4 py-2" : "btn-primary text-xs px-4 py-2"}
          onClick={() => run(state.saved ? workspace.unsave(paperId) : workspace.save(paperId))}
        >
          {state.saved ? "Remove from saved" : "Save paper"}
        </button>
        <label className="flex items-center gap-2 text-stone">
          Reading status
          <select
            className="input-field w-auto py-1"
            value={state.status ?? ""}
            onChange={(e) =>
              e.target.value &&
              run(workspace.setStatus(paperId, e.target.value as ReadingStatus))
            }
          >
            <option value="">Not set</option>
            {Object.entries(STATUS_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
      </div>

      <fieldset>
        <legend className="eyebrow text-ash mb-2">Collections</legend>
        <div className="flex flex-wrap gap-3">
          {collections.map((c) => (
            <label key={c.id} className="flex items-center gap-1.5 text-stone">
              <input
                type="checkbox"
                checked={state.collection_ids.includes(c.id)}
                onChange={(e) =>
                  run(
                    e.target.checked
                      ? workspace.addToCollection(c.id, paperId)
                      : workspace.removeFromCollection(c.id, paperId)
                  )
                }
              />
              {c.name}
            </label>
          ))}
        </div>
        <form onSubmit={createAndAdd} className="flex gap-2 mt-2">
          <input
            aria-label="New collection name"
            className="input-field py-1"
            placeholder="New collection"
            value={newCollection}
            onChange={(e) => setNewCollection(e.target.value)}
          />
          <button type="submit" disabled={!newCollection.trim()} className="btn-outline text-xs px-3 py-1">
            Add
          </button>
        </form>
      </fieldset>

      <fieldset>
        <legend className="eyebrow text-ash mb-2">Tags</legend>
        <div className="flex flex-wrap gap-3">
          {tags.map((tag) => (
            <label key={tag.id} className="flex items-center gap-1.5 text-stone">
              <input
                type="checkbox"
                checked={state.tags.some((t) => t.id === tag.id)}
                onChange={(e) =>
                  run(
                    e.target.checked
                      ? workspace.tagPaper(paperId, tag.id)
                      : workspace.untagPaper(paperId, tag.id)
                  )
                }
              />
              {tag.name}
            </label>
          ))}
        </div>
        <form onSubmit={createTag} className="flex gap-2 mt-2">
          <input
            aria-label="New tag name"
            className="input-field py-1"
            placeholder="New tag"
            maxLength={50}
            value={newTag}
            onChange={(e) => setNewTag(e.target.value)}
          />
          <button type="submit" disabled={!newTag.trim()} className="btn-outline text-xs px-3 py-1">
            Add tag
          </button>
        </form>
      </fieldset>

      <NoteEditor paperId={paperId} notes={state.notes} onChange={load} />
    </div>
  );
}
