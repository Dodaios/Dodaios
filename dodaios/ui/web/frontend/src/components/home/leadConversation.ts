import { useQuery } from "@tanstack/react-query";

import { fetchLeadSession } from "@/lib/agentChatApi";

/**
 * The one endless conversation: its id, so the list of earlier chats can
 * leave it out and the assistant's face can follow it, and the computer it
 * runs on ("" = this one). One cached query for every reader.
 */
export function useLeadConversation(): { id: string | null; computerId: string } {
  const lead = useQuery({
    queryKey: ["sidebar", "conversation"],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async () => {
      const session = await fetchLeadSession();
      return { id: session.session_id ?? null, computerId: session.computer_id ?? "" };
    },
  });
  return lead.data ?? { id: null, computerId: "" };
}
