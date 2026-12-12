import { useId } from 'react';

/** Ids linking a TabBar's tabs to their shared tabpanel. */
export function useTabIds() {
  const base = useId();
  return {
    tabId: (i) => `${base}-tab-${i}`,
    panelId: `${base}-panel`,
  };
}
