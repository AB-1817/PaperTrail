import Link from "next/link";
import { SiteHeader } from "@/components/layout/SiteHeader";
import { SiteFooter } from "@/components/layout/SiteFooter";
import { SearchBar } from "@/components/search/SearchBar";
import { SearchResultCard } from "@/components/papers/SearchResultCard";
import { searchPapers, Paper, ResponseMeta } from "@/lib/api/client";

interface SearchPageProps {
  searchParams: Promise<{ q?: string; page?: string; strategy?: string }>;
}

function pageHref(q: string, strategy: string, page: number): string {
  const params = new URLSearchParams({ q, strategy, page: String(page) });
  return `/search?${params.toString()}`;
}

export default async function SearchPage({ searchParams }: SearchPageProps) {
  const { q = "", page = "1", strategy = "hybrid_rrf" } = await searchParams;
  const pageNum = Math.max(parseInt(page, 10) || 1, 1);

  let papers: Paper[] = [];
  let meta: ResponseMeta | null = null;
  let errorMsg: string | null = null;

  if (q.trim()) {
    const res = await searchPapers(q, pageNum, strategy);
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

        {meta && !indexEmpty && (
          <div className="flex items-center justify-between border-b border-hairline pb-3 mb-6 text-xs text-ash">
            <span>
              <span className="font-semibold text-ink">{total}</span> ranked results for &ldquo;{q}&rdquo;
              {" "}from {meta.index_status?.indexed_papers ?? 0} indexed papers
            </span>
            <div className="flex items-center gap-2">
              <span className="text-mute">Strategy:</span>
              <span className="font-mono bg-canvas px-2 py-0.5 rounded-sm border border-hairline text-stone">
                {strategy}
              </span>
            </div>
          </div>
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
              <Link href={pageHref(q, strategy, pageNum - 1)} className="text-primary hover:underline">
                Previous
              </Link>
            )}
            <span>
              Page {pageNum} of {pageCount}
            </span>
            {pageNum < pageCount && (
              <Link href={pageHref(q, strategy, pageNum + 1)} className="text-primary hover:underline">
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
