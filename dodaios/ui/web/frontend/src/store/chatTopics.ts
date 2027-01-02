import { create } from "zustand";
import {
  assignTurnTopic,
  createSessionTopic,
  deleteSessionTopic,
  fetchSessionTopics,
  updateSessionTopic,
  type ChatTopic,
} from "@/lib/chatTopicsApi";

const FINAL_ONLY_STORAGE_KEY = "dodaios.chat.finalAnswersOnly.v1";

function readFinalOnlyPref(): boolean {
  try {
    return window.localStorage.getItem(FINAL_ONLY_STORAGE_KEY) === "true";
  } catch {
    return false;
  }
}

function writeFinalOnlyPref(enabled: boolean): void {
  try {
    window.localStorage.setItem(FINAL_ONLY_STORAGE_KEY, enabled ? "true" : "false");
  } catch {
    // Ignore restricted storage environments.
  }
}

export interface SessionTopicState {
  topics: ChatTopic[];
  turnTopics: Record<string, string>;
  activeTopicId: string | null;
  loaded: boolean;
}

const EMPTY_SESSION_TOPICS: SessionTopicState = {
  topics: [],
  turnTopics: {},
  activeTopicId: null,
  loaded: false,
};

interface ChatTopicsStore {
  bySession: Record<string, SessionTopicState>;
  finalAnswersOnly: boolean;
  loadSessionTopics: (sessionId: string) => Promise<void>;
  createTopic: (
    sessionId: string,
    input: { name: string; provider?: string; model?: string },
  ) => Promise<ChatTopic>;
  renameTopic: (
    sessionId: string,
    topicId: string,
    patch: { name?: string; provider?: string; model?: string },
  ) => Promise<ChatTopic>;
  deleteTopic: (sessionId: string, topicId: string) => Promise<void>;
  assignTurn: (sessionId: string, turnId: string, topicId: string | null) => Promise<void>;
  selectTopic: (sessionId: string, topicId: string | null) => void;
  setFinalAnswersOnly: (enabled: boolean) => void;
  toggleFinalAnswersOnly: () => void;
  resetForTests: () => void;
}

function recount(topics: ChatTopic[], turnTopics: Record<string, string>): ChatTopic[] {
  const counts = new Map<string, number>();
  for (const tid of Object.values(turnTopics)) {
    counts.set(tid, (counts.get(tid) ?? 0) + 1);
  }
  return topics.map((topic) => ({
    ...topic,
    turn_count: counts.get(topic.topic_id) ?? 0,
  }));
}

export function sessionTopicsOf(
  bySession: Record<string, SessionTopicState>,
  sessionId: string | null,
): SessionTopicState {
  if (!sessionId) return EMPTY_SESSION_TOPICS;
  return bySession[sessionId] ?? EMPTY_SESSION_TOPICS;
}

export const useChatTopicsStore = create<ChatTopicsStore>((set, get) => ({
  bySession: {},
  finalAnswersOnly: typeof window !== "undefined" ? readFinalOnlyPref() : false,

  async loadSessionTopics(sessionId: string) {
    if (!sessionId) return;
    try {
      const data = await fetchSessionTopics(sessionId);
      if (!data || !Array.isArray(data.topics)) return;
      set((state) => {
        const prev = state.bySession[sessionId] ?? EMPTY_SESSION_TOPICS;
        const stillExists =
          prev.activeTopicId !== null &&
          data.topics.some((topic) => topic.topic_id === prev.activeTopicId);
        return {
          bySession: {
            ...state.bySession,
            [sessionId]: {
              topics: data.topics,
              turnTopics: data.turn_topics ?? {},
              activeTopicId: stillExists ? prev.activeTopicId : null,
              loaded: true,
            },
          },
        };
      });
    } catch {
      // Offline, headless, or older backend: leave current state untouched.
    }
  },

  async createTopic(sessionId, input) {
    const topic = await createSessionTopic(sessionId, input);
    set((state) => {
      const prev = state.bySession[sessionId] ?? EMPTY_SESSION_TOPICS;
      return {
        bySession: {
          ...state.bySession,
          [sessionId]: {
            ...prev,
            topics: [...prev.topics, topic],
            activeTopicId: topic.topic_id,
            loaded: true,
          },
        },
      };
    });
    return topic;
  },

  async renameTopic(sessionId, topicId, patch) {
    const updated = await updateSessionTopic(sessionId, topicId, patch);
    set((state) => {
      const prev = state.bySession[sessionId] ?? EMPTY_SESSION_TOPICS;
      return {
        bySession: {
          ...state.bySession,
          [sessionId]: {
            ...prev,
            topics: prev.topics.map((t) => (t.topic_id === topicId ? updated : t)),
          },
        },
      };
    });
    return updated;
  },

  async deleteTopic(sessionId, topicId) {
    await deleteSessionTopic(sessionId, topicId);
    set((state) => {
      const prev = state.bySession[sessionId] ?? EMPTY_SESSION_TOPICS;
      const nextTurnTopics: Record<string, string> = {};
      for (const [turnId, tid] of Object.entries(prev.turnTopics)) {
        if (tid !== topicId) nextTurnTopics[turnId] = tid;
      }
      return {
        bySession: {
          ...state.bySession,
          [sessionId]: {
            ...prev,
            topics: prev.topics.filter((t) => t.topic_id !== topicId),
            turnTopics: nextTurnTopics,
            activeTopicId: prev.activeTopicId === topicId ? null : prev.activeTopicId,
          },
        },
      };
    });
  },

  async assignTurn(sessionId, turnId, topicId) {
    const res = await assignTurnTopic(sessionId, turnId, topicId);
    set((state) => {
      const prev = state.bySession[sessionId] ?? EMPTY_SESSION_TOPICS;
      const nextTurnTopics = { ...prev.turnTopics };
      if (res.topic_id) {
        nextTurnTopics[turnId] = res.topic_id;
      } else {
        delete nextTurnTopics[turnId];
      }
      return {
        bySession: {
          ...state.bySession,
          [sessionId]: {
            ...prev,
            turnTopics: nextTurnTopics,
            topics: recount(prev.topics, nextTurnTopics),
          },
        },
      };
    });
  },

  selectTopic(sessionId, topicId) {
    set((state) => {
      const prev = state.bySession[sessionId] ?? EMPTY_SESSION_TOPICS;
      return {
        bySession: {
          ...state.bySession,
          [sessionId]: {
            ...prev,
            activeTopicId: topicId,
          },
        },
      };
    });
  },

  setFinalAnswersOnly(enabled) {
    if (typeof window !== "undefined") writeFinalOnlyPref(enabled);
    set({ finalAnswersOnly: enabled });
  },

  toggleFinalAnswersOnly() {
    get().setFinalAnswersOnly(!get().finalAnswersOnly);
  },

  resetForTests() {
    set({ bySession: {}, finalAnswersOnly: false });
  },
}));
