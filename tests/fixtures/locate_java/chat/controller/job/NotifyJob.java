@RestController
@RequestMapping("/notify/job")
public class NotifyJob {

    @Resource
    private NotifyLogic notifyLogic;

    @PostMapping("/feedback/handle")
    public void handleFeedback() {
        notifyLogic.handleFeedback();
    }
}
