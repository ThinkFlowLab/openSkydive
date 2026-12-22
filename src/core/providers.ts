// The one list of model providers. The bridge and the core read the same file.
import listed from "../../bridge/openskydive_bridge/providers.json";

export interface ProviderInfo {
  id: string;
  name: string;
  /** The variable that holds its key, or null when it needs none. */
  keyVariable: string | null;
  /** Where to get a key, or null when the app cannot say. */
  keyPage: string | null;
}

export const PROVIDER_LIST: readonly ProviderInfo[] = listed;
