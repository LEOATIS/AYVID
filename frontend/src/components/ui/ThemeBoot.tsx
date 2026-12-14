/**
 * Inline script injected pre-paint to set the correct theme class
 * before the first render — eliminates flash-of-wrong-theme.
 *
 * Default behaviour:
 *   - If the user has explicitly chosen 'light' / 'dark' / 'system' before,
 *     honour their stored preference verbatim.
 *   - Marketing routes (/, /approach, /about, /notes, /contact) always
 *     render light: the public site is the white-slate studio register.
 *   - The research workspace keeps its dark default unless the visitor
 *     chose otherwise with its theme toggle.
 *   - ThemeRouteSync re-applies the same rule on client-side navigation.
 *   - On /console/* with no stored preference, fall through to OS
 *     preference (system) so operators using a light IDE keep their flow.
 */
export function ThemeBootScript() {
  // The public site (home, approach, about, notes, contact) is the light
  // studio register and always renders light. The console respects the
  // visitor's stored or system preference. Everything else (the research
  // workspace) keeps its dark default.
  const code = `(function(){try{var stored=localStorage.getItem('ayvid-theme');var path=location.pathname||'/';var onConsole=path.indexOf('/console')===0;var marketing=path==='/'||/^\\/(approach|about|notes|contact)(\\/|$)/.test(path);var effective=marketing?'light':onConsole?(stored||'system'):(stored||'dark');var prefersDark=matchMedia('(prefers-color-scheme: dark)').matches;var isDark=effective==='dark'||(effective==='system'&&prefersDark);var r=document.documentElement;r.classList.toggle('dark',isDark);r.dataset.theme=isDark?'dark':'light';}catch(e){}})();`;
  return <script dangerouslySetInnerHTML={{ __html: code }} />;
}
