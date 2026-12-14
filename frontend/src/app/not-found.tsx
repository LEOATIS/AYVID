import Link from "next/link";
import { ArrowRight } from "lucide-react";
import { MarketingNav } from "@/components/marketing/MarketingNav";
import { MarketingFooter } from "@/components/marketing/MarketingFooter";

export const metadata = {
  title: "Page not found",
};

export default function NotFound() {
  return (
    <div className="marketing-shell flex min-h-screen flex-col" data-theme="dark">
      <MarketingNav />
      <main className="flex-1 pt-[88px] sm:pt-[100px]">
        <section className="container-page section-y">
          <p className="eyebrow">404</p>
          <h1 className="font-display display-1 mt-6 max-w-[16ch] text-fg">No evidence for this page.</h1>
          <p className="lede mt-7 max-w-[52ch]">
            The address may be mistyped, or the page has moved. Everything else is cited to a source.
          </p>
          <div className="mt-10 flex flex-wrap gap-2">
            <Link href="/" className="btn-primary">
              Back to the home page <ArrowRight className="h-3.5 w-3.5" aria-hidden />
            </Link>
            <Link href="/contact" className="btn-ghost">
              Contact the founder
            </Link>
          </div>
        </section>
      </main>
      <MarketingFooter />
    </div>
  );
}
