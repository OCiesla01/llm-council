import { createContext, useContext } from 'react';

// Whether the model list failed to load, and how to retry. Provided by App.
export const ModelsStatusContext = createContext({ failed: false, retry: null });

export function useModelsStatus() {
  return useContext(ModelsStatusContext);
}
