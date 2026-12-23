@Component
public class NotifyLogic {
    private final ICatalogItemService catalogItemService;

    public NotifyLogic(ICatalogItemService catalogItemService) {
        this.catalogItemService = catalogItemService;
    }

    @Scheduled(cron = "0 0 * * * ?")
    public void handleFeedback() {
        catalogItemService.getById(1);
    }
}
