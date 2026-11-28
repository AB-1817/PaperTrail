"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { SiteHeader } from "@/components/layout/SiteHeader";
import { SiteFooter } from "@/components/layout/SiteFooter";
import { Empty, ErrorBox, Loading, PageShellTitle } from "@/components/ui/States";
import { ApiError, Review, reviews as api } from "@/lib/api/client";

export default function ReviewsPage() {
  const [reviews, setReviews] = useState<Review[] | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");

  const load = useCallback(async () => {
    const response = await api.list();
    setError(response.error);
    setReviews(response.data);
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  async function create(e: React.FormEvent) {
    e.preventDefault();
    const response = await api.create(title.trim(), description.trim());
    if (response.error) return setError(response.error);
    setTitle("");
    setDescription("");
    await load();
  }

  return (
    <div className="min-h-screen flex flex-col bg-canvas">
      <SiteHeader />
      <main className="flex-1 max-w-5xl w-full mx-auto px-6 py-12">
        <PageShellTitle eyebrow="Synthesis" title="Literature Review Studio">
          Generate sections from 2 to 20 papers, with every claim checked against its source.
        </PageShellTitle>
        <ErrorBox error={error} />
        <form onSubmit={create} className="card mb-8 space-y-3">
          <label className="block text-xs font-medium text-stone">
            Project title
            <input
              className="input-field mt-1 w-full"
              required
              maxLength={255}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
          </label>
          <label className="block text-xs font-medium text-stone">
            Description
            <textarea
              className="input-field mt-1 w-full"
              rows={2}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </label>
          <button type="submit" disabled={!title.trim()} className="btn-primary text-xs">
            Create project
          </button>
        </form>

        {reviews === null ? (
          !error && <Loading label="Loading reviews…" />
        ) : reviews.length === 0 ? (
          <Empty title="No review projects yet" />
        ) : (
          <ul className="grid grid-cols-1 md:grid-cols-2 gap-5">
            {reviews.map((review) => (
              <li key={review.id}>
                <Link href={`/reviews/${review.id}`} className="card-hover block h-full">
                  <h3 className="text-base font-medium text-ink">{review.title}</h3>
                  {review.description && (
                    <p className="text-xs text-ash mt-1 line-clamp-2">{review.description}</p>
                  )}
                  <p className="mt-4 text-xs text-ash">
                    {review.paper_count} papers · {review.status}
                  </p>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </main>
      <SiteFooter />
    </div>
  );
}
