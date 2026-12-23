public class CatalogDetailService {
    @Resource
    private ICatalogItemService catalogItemService;
    @Resource
    private CatalogLookupService catalogLookupService;

    public CatalogDetail getDetail(DetailRequest request) {
        return catalogLookupService.lookup(request);
    }
}
