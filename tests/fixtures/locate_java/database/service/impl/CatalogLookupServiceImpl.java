import com.example.catalog.database.mapper.CatalogItemMapper;
import org.mockito.Mockito;

public class CatalogLookupServiceImpl implements CatalogLookupService {
    private CatalogItemMapper catalogItemMapper;

    public CatalogDetail lookup(DetailRequest request) {
        return catalogItemMapper.lookup(request);
    }
}
