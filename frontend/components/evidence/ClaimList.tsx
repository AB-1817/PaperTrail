"use client";

import { useState } from "react";
import Link from "next/link";
import type { EvidenceCitation, StoredCitation } from "@/lib/api/client";

/** One citation, whether it came from an answer or from a stored review section. */
export interface ShownCitation {
  paperId: string | null;
  paperTitle: string | null;
  page: number | null;
  section: string | null;
  source: "full_text" | "abstract" | null;
  quote: string | null;
  passage: string | null;
  found: boolean;
  verdict: "supports" | "contradicts" | "does not support" | "not checked";
  score: number | null;
  note: string | null;
}

export interface ShownClaim {
  text: string;
  grounded: boolean;
  citations: ShownCitation[];
}

export function fromAnswer(c: EvidenceCitation): ShownCitation {
  return {
    paperId: c.paper_id,
    paperTitle: c.paper_title,
    page: c.page_number,
    section: c.section,
    source: c.source,
    quote: c.quote,
    passage: c.passage,
    found: c.structural.structural_valid === true,
    verdict: !c.semantic
      ? "not checked"
      : c.semantic.supports
        ? "supports"
        : c.semantic.contradicts
          ? "contradicts"
          : "does not support",
    score: c.semantic?.entailment_score ?? null,
    note: c.note,
  };
}

export function fromStored(c: StoredCitation): ShownCitation {
  return {
    paperId: c.paper_id,
    paperTitle: c.paper_title,
    page: c.page_number,
    section: c.section_ref,
    source: c.evidence_source,
    quote: c.quote,
    passage: c.evidence_text,
    found: c.structural_valid === true,
    verdict:
      c.semantic_valid === null
        ? "not checked"
        : c.semantic_valid
          ? "supports"
          : "does not support",
    score: c.semantic_score,
    note: c.validation_note,
  };
}

export function ClaimList({ claims }: { claims: ShownClaim[] }) {
  const [open, setOpen] = useState<{ claim: number; citation: number } | null>(null);
  const shown = open ? claims[open.claim]?.citations[open.citation] : undefined;
  let number = 0;

  return (
    <div className={shown ? "grid gap-5 lg:grid-cols-2" : ""}>
      <ol className="space-y-3">
        {claims.map((claim, i) => (
          <li key={i} className="text-sm leading-relaxed" data-testid="claim">
            <span className={claim.grounded ? "text-ink" : "text-stone"}>{claim.text}</span>{" "}
            {claim.citations.map((_, j) => {
              number += 1;
              return (
                <button
                  key={j}
                  type="button"
                  onClick={() => setOpen({ claim: i, citation: j })}
                  aria-label={`Show source ${number}`}
                  className="text-xs text-primary hover:underline align-super mr-1"
                >
                  [{number}]
                </button>
              );
            })}
            <span
              data-testid="claim-status"
              className={`text-[10px] eyebrow border rounded-full px-2 py-0.5 ${
                claim.grounded ? "border-sage-pale text-olive" : "border-error/40 text-error"
              }`}
            >
              {claim.grounded
                ? "Verified"
                : claim.citations.length === 0
                  ? "No citation"
                  : "Unverified"}
            </span>
          </li>
        ))}
      </ol>

      {shown && (
        <aside aria-label="Source passage" className="card self-start text-xs space-y-2">
          <div className="flex items-start justify-between gap-3">
            <p className="font-medium text-ink">
              {shown.paperTitle ?? "Source not found in the library"}
            </p>
            <button type="button" onClick={() => setOpen(null)} className="text-ash">
              Close
            </button>
          </div>
          <p className="text-ash">
            {shown.source === "abstract" ? "Abstract" : (shown.section ?? "Full text")}
            {shown.page ? ` · page ${shown.page}` : ""}
          </p>
          <dl className="grid grid-cols-2 gap-1 text-stone">
            <dt>Quoted words found</dt>
            <dd>{shown.found ? "yes" : "no"}</dd>
            <dt>Does the passage support it?</dt>
            <dd>
              {shown.verdict}
              {shown.score !== null ? ` (entailment ${shown.score.toFixed(2)})` : ""}
            </dd>
          </dl>
          {shown.quote && <p className="text-stone">Quoted: “{shown.quote}”</p>}
          {shown.passage && (
            <blockquote className="border-l-2 border-hairline pl-3 text-ash max-h-80 overflow-y-auto">
              {shown.passage}
            </blockquote>
          )}
          {shown.paperId && (
            <Link href={`/papers/${shown.paperId}`} className="text-primary hover:underline">
              Open paper
            </Link>
          )}
        </aside>
      )}
    </div>
  );
}
