import Link from "next/link";
import { ArrowRight } from "lucide-react";
import { StudioNav } from "@/components/marketing/studio/StudioNav";
import { StudioFooter } from "@/components/marketing/studio/StudioFooter";

export const metadata = {
  title: "Page not found",
};

export default function NotFound() {
  return (
    <div className="marketing-shell studio flex min-h-screen flex-col" data-theme="light">
      <div className="studio-bg studio-bg-quiet" aria-hidden />
      <StudioNav />
      <main className="flex flex-1 items-end px-6 pb-24 pt-40 md:px-12 md:pb-32">
        <section>
          <p className="studio-label">[ 404 ]</p>
          <h1 className="studio-h1 mt-6 max-w-[16ch]">No evidence for this page.</h1>
          <p className="studio-body mt-7 max-w-[52ch]">
            The address may be mistyped, or the page has moved. Everything else is cited to a source.
          </p>
          <div className="mt-10 flex flex-wrap gap-2.5">
            <Link href="/" className="studio-pill studio-pill-solid group">
              Back to the home page
              <span className="studio-orb">
                <ArrowRight className="h-4 w-4" aria-hidden />
              </span>
            </Link>
            <Link href="/contact" className="studio-pill group">
              Contact the founder
              <span className="studio-orb">
                <ArrowRight className="h-4 w-4" aria-hidden />
              </span>
            </Link>
          </div>
        </section>
      </main>
      <StudioFooter />
    </div>
  );
}
