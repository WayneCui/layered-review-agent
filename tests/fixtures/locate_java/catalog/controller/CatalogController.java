@RestController
@RequestMapping("/catalog")
public class CatalogController {

    @Resource
    private CatalogQueryService queryService;
    @Resource
    private CatalogDetailService detailService;

    @PostMapping("/recent")
    public List<RecentCatalogItem> recent(RecentRequest request) {
        return queryService.listRecentProd7Days();
    }

    @PostMapping("/detail")
    public CatalogDetail detail(DetailRequest request) {
        return detailService.getDetail(request);
    }
}
