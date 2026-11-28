"use client";

import type { RAGResult } from "@/lib/api/client";
import { ClaimList, fromAnswer } from "@/components/evidence/ClaimList";

const LABELS: Record<RAGResult["grounding_status"], string> = {
  grounded: "Grounded",
  insufficient: "Insufficient evidence",
  insufficient_evidence: "No answer from the evidence",
};

export function AnswerView({ result }: { result: RAGResult }) {
  const { evidence } = result;
  return (
    <section aria-label="Answer" className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <span
          data-testid="grounding-badge"
          className={`text-xs border rounded-full px-3 py-1 ${
            result.grounding_status === "grounded"
              ? "border-sage-pale text-olive"
              : "border-error/40 text-error"
          }`}
        >
          {LABELS[result.grounding_status]} ·{" "}
          {Math.round(result.grounded_claim_fraction * 100)}% of claims verified
        </span>
        <span className="text-[11px] text-ash">
          {evidence.full_text_passages} full-text passages, {evidence.abstracts} abstracts
          {evidence.excluded_as_suspicious > 0 &&
            `, ${evidence.excluded_as_suspicious} excluded as suspicious`}
        </span>
      </div>
      {result.message && <p className="text-xs text-stone">{result.message}</p>}
      {result.semantic_validation === "unavailable" && (
        <p role="alert" className="text-xs text-error">
          The support check is unavailable, so no claim could be verified.
        </p>
      )}
      {result.claims.length > 0 ? (
        <ClaimList
          claims={result.claims.map((claim) => ({
            text: claim.text,
            grounded: claim.grounded,
            citations: claim.citations.map(fromAnswer),
          }))}
        />
      ) : (
        <p className="text-sm text-ink whitespace-pre-wrap">{result.answer}</p>
      )}
    </section>
  );
}
