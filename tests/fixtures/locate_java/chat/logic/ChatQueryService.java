public class ChatQueryService {
    @Resource
    private CatalogLookupService catalogLookupService;

    public List<ChatSession> listRecentSessions(RecentRequest request) {
        return List.of();
    }

    public List<ChatSession> searchHistory(SearchRequest request) {
        return List.of();
    }

    public ChatDetail queryDetail(DetailRequest request) {
        return catalogLookupService.lookupChat(request);
    }

    public List<ChatSession> querySessions(QueryRequest request) {
        return List.of();
    }
}
