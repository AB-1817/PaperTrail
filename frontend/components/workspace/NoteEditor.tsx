"use client";

import { useState } from "react";
import { ApiError, Note, workspace } from "@/lib/api/client";
import { ErrorBox } from "@/components/ui/States";

export function NoteItem({ note, onChange }: { note: Note; onChange: () => void }) {
  const [draft, setDraft] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  async function run(action: Promise<{ error: ApiError | null }>) {
    const result = await action;
    setError(result.error);
    if (!result.error) {
      setDraft(null);
      onChange();
    }
  }

  return (
    <li className="border border-hairline rounded-md p-3 space-y-2" data-testid="note">
      <ErrorBox error={error} />
      {draft === null ? (
        <>
          <p className="text-stone whitespace-pre-wrap">{note.content}</p>
          <div className="flex gap-3">
            <button type="button" className="text-primary" onClick={() => setDraft(note.content)}>
              Edit note
            </button>
            <button
              type="button"
              className="text-error"
              onClick={() => run(workspace.deleteNote(note.id))}
            >
              Delete note
            </button>
          </div>
        </>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            run(workspace.updateNote(note.id, draft.trim()));
          }}
          className="space-y-2"
        >
          <textarea
            aria-label="Edit note text"
            className="input-field w-full"
            rows={3}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
          />
          <div className="flex gap-2">
            <button type="submit" disabled={!draft.trim()} className="btn-primary text-xs px-3 py-1">
              Save changes
            </button>
            <button type="button" className="text-ash" onClick={() => setDraft(null)}>
              Cancel
            </button>
          </div>
        </form>
      )}
    </li>
  );
}

export function NoteEditor({
  paperId,
  notes,
  onChange,
}: {
  paperId: string;
  notes: Note[];
  onChange: () => void;
}) {
  const [content, setContent] = useState("");
  const [error, setError] = useState<ApiError | null>(null);

  async function add(e: React.FormEvent) {
    e.preventDefault();
    const result = await workspace.addNote(paperId, content.trim());
    setError(result.error);
    if (!result.error) {
      setContent("");
      onChange();
    }
  }

  return (
    <div className="space-y-2">
      <p className="eyebrow text-ash">Notes</p>
      <ErrorBox error={error} />
      <ul className="space-y-2">
        {notes.map((note) => (
          <NoteItem key={note.id} note={note} onChange={onChange} />
        ))}
      </ul>
      <form onSubmit={add} className="space-y-2">
        <textarea
          aria-label="New note"
          className="input-field w-full"
          rows={2}
          placeholder="Write a note"
          value={content}
          onChange={(e) => setContent(e.target.value)}
        />
        <button type="submit" disabled={!content.trim()} className="btn-outline text-xs px-3 py-1">
          Add note
        </button>
      </form>
    </div>
  );
}
