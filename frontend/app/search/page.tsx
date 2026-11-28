import Link from "next/link";
import { SiteHeader } from "@/components/layout/SiteHeader";
import { SiteFooter } from "@/components/layout/SiteFooter";
import { SearchBar } from "@/components/search/SearchBar";
import { SearchFilters, SearchParams } from "@/components/search/SearchFilters";
import { SearchResultCard } from "@/components/papers/SearchResultCard";
import { searchPapers, Paper, ResponseMeta } from "@/lib/api/client";

interface SearchPageProps {
  searchParams: Promise<SearchParams>;
}

function pageHref(params: SearchParams, page: number): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value) query.set(key, value);
  }
  query.set("page", String(page));
  return `/search?${query.toString()}`;
}

function year(value: string | undefined): number | undefined {
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : undefined;
}

export default async function SearchPage({ searchParams }: SearchPageProps) {
  const params = await searchParams;
  const { q = "", page = "1", strategy = "hybrid_rrf", source } = params;
  const pageNum = Math.max(parseInt(page, 10) || 1, 1);

  let papers: Paper[] = [];
  let meta: ResponseMeta | null = null;
  let errorMsg: string | null = null;

  if (q.trim()) {
    const res = await searchPapers(q, pageNum, strategy, {
      year_from: year(params.year_from),
      year_to: year(params.year_to),
      open_access: params.open_access === "true" ? true : undefined,
      source_providers: source ? [source] : undefined,
    });
    if (res.error) {
      errorMsg = res.error.message;
    } else {
      papers = res.data || [];
      meta = res.meta;
    }
  }

  const total = meta?.total ?? 0;
  const pageCount = Math.ceil(total / (meta?.per_page ?? 20));
  const indexEmpty = meta?.index_status?.state === "empty";

  return (
    <div className="min-h-screen flex flex-col bg-canvas">
      <SiteHeader />

      <main className="flex-1 max-w-6xl w-full mx-auto px-6 py-10">
        <div className="mb-8">
          <SearchBar initialQuery={q} />
        </div>

        {q.trim() && <SearchFilters key={JSON.stringify(params)} params={params} />}

        {meta && !indexEmpty && (
          <p className="border-b border-hairline pb-3 mb-6 text-xs text-ash">
            <span className="font-semibold text-ink">{total}</span> ranked results for &ldquo;{q}&rdquo;
            {" "}from {meta.index_status?.indexed_papers ?? 0} indexed papers
          </p>
        )}

        {errorMsg && (
          <div
            role="alert"
            className="p-4 mb-6 text-xs bg-surface border border-error/30 text-error rounded-lg"
          >
            Search failed. {errorMsg}
          </div>
        )}

        {meta?.degraded && (
          <div
            role="status"
            className="p-4 mb-6 text-xs bg-surface border border-gold/40 text-stone rounded-lg"
          >
            Partial results. Some matches were removed from the library and are not shown.
          </div>
        )}

        {papers.length > 0 ? (
          <div className="space-y-3">
            {papers.map((paper) => (
              <SearchResultCard key={paper.id} paper={paper} />
            ))}
          </div>
        ) : (
          !errorMsg && (
            <div className="text-center py-20 bg-surface border border-hairline rounded-lg">
              <p className="text-sm text-stone">
                {indexEmpty
                  ? "The search index is empty."
                  : q
                    ? "No papers found matching your query."
                    : "Type a keyword, title, author, or concept above to begin searching."}
              </p>
              <p className="text-xs text-ash mt-1">
                {indexEmpty
                  ? "Papers appear here after the background worker has indexed them."
                  : "Search covers the papers already collected in this library."}
              </p>
            </div>
          )
        )}

        {pageCount > 1 && (
          <nav
            aria-label="Search result pages"
            className="flex items-center justify-center gap-4 mt-8 text-xs text-ash"
          >
            {pageNum > 1 && (
              <Link href={pageHref(params, pageNum - 1)} className="text-primary hover:underline">
                Previous
              </Link>
            )}
            <span>
              Page {pageNum} of {pageCount}
            </span>
            {pageNum < pageCount && (
              <Link href={pageHref(params, pageNum + 1)} className="text-primary hover:underline">
                Next
              </Link>
            )}
          </nav>
        )}
      </main>

      <SiteFooter />
    </div>
  );
}
