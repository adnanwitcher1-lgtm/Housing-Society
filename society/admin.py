from django.contrib import admin

from .models import Block, Phase, Plot, Society

admin.site.register(Society)
admin.site.register(Phase)
admin.site.register(Block)


@admin.register(Plot)
class PlotAdmin(admin.ModelAdmin):
    list_display = ("plot_number", "block", "size_marla", "category", "price", "status", "owner_name")
    list_filter = ("status", "category", "block")
    search_fields = ("plot_number", "owner_name")
