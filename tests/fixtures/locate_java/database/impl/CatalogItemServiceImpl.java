public class CatalogItemServiceImpl implements ICatalogItemService {
    @Resource
    private CatalogLookupService catalogLookupService;
    @Resource
    private CatalogItemMapper catalogItemMapper;

    public CatalogItem getById(long id) {
        return catalogItemMapper.selectById(id);
    }
}
