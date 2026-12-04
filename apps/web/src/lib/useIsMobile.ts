import { useEffect, useState } from 'react';

/** Below Chakra's `md` breakpoint (48em) — phones and narrow windows. */
const QUERY = '(max-width: 47.99em)';

function matches(): boolean {
  return typeof window !== 'undefined' && Boolean(window.matchMedia?.(QUERY).matches);
}

/**
 * True on phone-width screens. Used where the mobile layout is a different
 * component (e.g. run cards instead of a table) rather than a restyle, so only
 * one of the two is in the DOM.
 */
export function useIsMobile(): boolean {
  const [mobile, setMobile] = useState(matches);
  useEffect(() => {
    const mql = window.matchMedia?.(QUERY);
    if (!mql) return;
    const onChange = () => setMobile(mql.matches);
    onChange();
    mql.addEventListener('change', onChange);
    return () => mql.removeEventListener('change', onChange);
  }, []);
  return mobile;
}
