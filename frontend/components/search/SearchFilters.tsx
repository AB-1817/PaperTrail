/** The search page's address parameters. */
export type SearchParams = Partial<
  Record<
    "q" | "page" | "strategy" | "year_from" | "year_to" | "open_access" | "source",
    string
  >
>;

const STRATEGIES = [
  ["hybrid_rrf", "Keyword and meaning"],
  ["bm25_only", "Keyword only"],
  ["dense_only", "Meaning only"],
  ["hybrid_rerank", "Keyword and meaning, reranked (slower)"],
] as const;

const SOURCES = [
  ["openalex", "OpenAlex"],
  ["arxiv", "arXiv"],
  ["semantic_scholar", "Semantic Scholar"],
  ["crossref", "Crossref"],
] as const;

/** A plain form: applying it reloads the first page of results with the new parameters. */
export function SearchFilters({ params }: { params: SearchParams }) {
  return (
    <form
      action="/search"
      method="get"
      aria-label="Search filters"
      className="flex flex-wrap items-end gap-3 mb-6 text-xs text-stone"
    >
      <input type="hidden" name="q" value={params.q ?? ""} />
      <label>
        Strategy
        <select
          name="strategy"
          defaultValue={params.strategy ?? "hybrid_rrf"}
          className="input-field mt-1"
        >
          {STRATEGIES.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
      {(["year_from", "year_to"] as const).map((name) => (
        <label key={name}>
          {name === "year_from" ? "From year" : "To year"}
          <input
            type="number"
            name={name}
            min={1000}
            max={2100}
            defaultValue={params[name] ?? ""}
            className="input-field w-28 mt-1"
          />
        </label>
      ))}
      <label>
        Source
        <select name="source" defaultValue={params.source ?? ""} className="input-field mt-1">
          <option value="">Any</option>
          {SOURCES.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <label className="flex items-center gap-2 py-2">
        <input
          type="checkbox"
          name="open_access"
          value="true"
          defaultChecked={params.open_access === "true"}
        />
        Open access only
      </label>
      <button type="submit" className="btn-outline text-xs px-4 py-2">
        Apply filters
      </button>
    </form>
  );
}
