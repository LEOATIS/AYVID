/** Session flag: the intro loader has played in this browser session. */
export const SEEN_KEY = "ayvid-intro";

/**
 * Runs inline before first paint on the home page and decides whether the
 * loader plays. It plays once per browser session; reduced-motion visitors
 * and return visits go straight to the page. (Kept out of the client
 * component so the server can inline it as a plain string.)
 */
export const INTRO_BOOT = `(function(){try{var d=document.documentElement;var rm=matchMedia('(prefers-reduced-motion: reduce)').matches;var seen=sessionStorage.getItem('${SEEN_KEY}')==='1';d.dataset.intro=(rm||seen)?'done':'pending';}catch(e){document.documentElement.dataset.intro='done';}})();`;
