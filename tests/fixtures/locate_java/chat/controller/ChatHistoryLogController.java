@RestController
@RequestMapping("/chat-log")
public class ChatHistoryLogController {

    @Resource
    private ChatHistoryLogService chatHistoryLogService;

    @PostMapping("/chat-sessions/search")
    public List<ChatSession> searchSessions(SearchRequest request) {
        return chatHistoryLogService.searchSessions(request);
    }

    @GetMapping("/chat-sessions/{docId}")
    public ChatSession getSessionByDocId(String docId) {
        return chatHistoryLogService.getSessionByDocId(docId);
    }
}
