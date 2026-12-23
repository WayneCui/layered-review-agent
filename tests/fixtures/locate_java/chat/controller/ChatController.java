@RestController
@RequestMapping("/chat")
public class ChatController {

    @Resource
    private ChatQueryService chatQueryService;
    @Resource
    private ChatSessionService chatSessionService;

    @PostMapping("/history/recent")
    public List<ChatSession> recent(RecentRequest request) {
        return chatQueryService.listRecentSessions(request);
    }

    @PostMapping("/history/search")
    public List<ChatSession> search(SearchRequest request) {
        return chatQueryService.searchHistory(request);
    }

    @PostMapping("/detail")
    public ChatDetail detail(DetailRequest request) {
        return chatQueryService.queryDetail(request);
    }

    @PostMapping("/title/modify")
    public void modifyTitle(TitleRequest request) {
        chatSessionService.rename(request);
    }

    @PostMapping("/query")
    public List<ChatSession> query(QueryRequest request) {
        return chatQueryService.querySessions(request);
    }
}
