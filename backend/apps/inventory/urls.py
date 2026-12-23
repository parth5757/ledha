from rest_framework.routers import SimpleRouter

from . import views

router = SimpleRouter()
router.register("warehouses", views.WarehouseViewSet, basename="warehouse")
router.register("stock/summary", views.StockBalanceViewSet, basename="stock-balance")
router.register("stock/movements", views.StockMovementViewSet, basename="stock-movement")
router.register("stock/transfers", views.StockTransferViewSet, basename="stock-transfer")
router.register("stock/adjustments", views.StockAdjustmentViewSet, basename="stock-adjustment")

urlpatterns = router.urls
