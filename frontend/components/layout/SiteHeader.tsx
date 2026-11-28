"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import type { User } from "@supabase/supabase-js";
import { createClient } from "@/lib/supabase/client";
import { ThemeToggle } from "@/components/ThemeToggle";

export function SiteHeader() {
  const [user, setUser] = useState<User | null>(null);

  useEffect(() => {
    try {
      const supabase = createClient();
      supabase.auth.getUser().then(({ data }) => {
        setUser(data.user);
      }).catch(() => {
        // Supabase offline or unconfigured in dev
      });

      const { data: authListener } = supabase.auth.onAuthStateChange(
        (_event, session) => {
          setUser(session?.user ?? null);
        }
      );

      return () => {
        authListener?.subscription?.unsubscribe();
      };
    } catch {
      // Ignored in dev/offline
    }
  }, []);

  async function signOut() {
    await createClient().auth.signOut();
    // A full navigation drops every page's signed-in state.
    window.location.assign("/");
  }

  return (
    <header className="sticky top-0 z-50 w-full backdrop-blur border-b" style={{ backgroundColor: "color-mix(in srgb, var(--color-canvas) 90%, transparent)", borderColor: "var(--color-hairline)" }}>
      <div className="max-w-6xl mx-auto flex h-14 items-center justify-between px-6">
        {/* Wordmark + Nav */}
        <div className="flex items-center gap-8">
          <Link
            href="/"
            className="font-semibold text-base text-stone tracking-tight flex items-center gap-2"
            style={{ fontFamily: "var(--font-inter), Inter, system-ui, sans-serif" }}
          >
            <span className="w-2 h-2 rounded-full bg-primary inline-block" />
            PaperTrail
          </Link>

          <nav className="hidden md:flex items-center gap-6 text-sm text-stone">
            <Link href="/search" className="hover:text-ink transition-colors">
              Search
            </Link>
            <Link href="/rag" className="hover:text-ink transition-colors">
              Ask
            </Link>
            <Link href="/graph" className="hover:text-ink transition-colors">
              Citation Graph
            </Link>
            <Link href="/recommendations" className="hover:text-ink transition-colors">
              Recommendations
            </Link>
            <Link href="/reviews" className="hover:text-ink transition-colors">
              Reviews
            </Link>
            <Link href="/evaluation" className="hover:text-ink transition-colors">
              Eval Lab
            </Link>
          </nav>
        </div>

        {/* Auth Controls + Theme Toggle */}
        <div className="flex items-center gap-3">
          <ThemeToggle />
          {user ? (
            <div className="flex items-center gap-2">
              <Link href="/workspace" className="btn-secondary text-xs px-4 py-1.5">
                <span className="w-1.5 h-1.5 rounded-full bg-green-400" />
                Workspace
              </Link>
              <button
                type="button"
                onClick={signOut}
                className="text-xs font-medium text-stone hover:text-ink px-3 py-1.5"
              >
                Sign out
              </button>
            </div>
          ) : (
            <div className="flex items-center gap-2">
              <Link
                href="/login"
                className="text-xs font-medium text-stone hover:text-ink px-3 py-1.5 transition-colors"
              >
                Sign in
              </Link>
              <Link
                href="/register"
                className="btn-primary text-xs px-4 py-1.5"
              >
                Register
              </Link>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
