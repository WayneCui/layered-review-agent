public class ChatHistoryLogService {
    @Resource
    private CatalogLookupService catalogLookupService;

    public List<ChatSession> searchSessions(SearchRequest request) {
        return catalogLookupService.lookupSessions(request);
    }

    public ChatSession getSessionByDocId(String docId) {
        return catalogLookupService.lookupSession(docId);
    }
}
