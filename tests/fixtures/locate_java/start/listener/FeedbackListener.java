@Component
public class FeedbackListener {

    @Resource
    private ICatalogItemService catalogItemService;

    @EventListener
    public void handleFeedbackEvent(FeedbackEvent event) {
        catalogItemService.getById(event.itemId());
    }
}
