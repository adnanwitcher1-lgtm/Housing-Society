from django.contrib import admin

from .models import FollowUp, Lead, LeadActivity, SiteVisit

admin.site.register(Lead)
admin.site.register(LeadActivity)
admin.site.register(FollowUp)
admin.site.register(SiteVisit)
