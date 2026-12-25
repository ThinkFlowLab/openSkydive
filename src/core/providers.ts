// The one list of model providers. The bridge and the core read the same file.
import listed from "../../bridge/openskydive_bridge/providers.json";

export interface ProviderInfo {
  id: string;
  name: string;
  /** Its server, or null when the person enters the address. */
  address: string | null;
  /** The variable that holds its key, or null when it needs none. */
  keyVariable: string | null;
  /** Where to get a key, or null when the app cannot say. */
  keyPage: string | null;
  /** True when it can work without its key. */
  keyOptional: boolean;
  /** The one model filled in for the person, or empty when the server names its own. */
  suggestedModel: string;
  /** Shown in an empty model field. */
  exampleModel: string;
  /** What a person has to do besides choosing it, or empty. */
  about: string;
}

export const PROVIDER_LIST: readonly ProviderInfo[] = listed;
