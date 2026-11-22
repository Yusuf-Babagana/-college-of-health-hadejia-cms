import csv
import json
import logging

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils.decorators import method_decorator
from django.utils.html import format_html
from django.views.decorators.csrf import csrf_exempt
from django.views.generic import CreateView, FormView, ListView, UpdateView, View

from apps.academics import selectors as academic_selectors
from apps.academics.selectors import get_active_sessions
from apps.core.constants import Level, Role
from apps.core.mixins import PaginatedListMixin, RoleRequiredMixin
from apps.departments.selectors import get_active_departments

from . import paystack, selectors, services
from .forms import (
    BulkInvoiceGenerateAllFeeTypesForm,
    BulkInvoiceGenerateForm,
    FeeStructureForm,
    FeeTypeForm,
    IndividualInvoiceGenerateForm,
    RecordOfflinePaymentForm,
)
from .models import FeeStructure, FeeType, Invoice, Payment

logger = logging.getLogger('apps')


class FinanceManagementRoleMixin(RoleRequiredMixin):
    """FR-FIN-01: fee structure management is the Bursar's job."""
    allowed_roles = (Role.BURSAR, Role.SUPER_ADMIN)


class FeeTypeListView(FinanceManagementRoleMixin, PaginatedListMixin, ListView):
    """Bursar manages the different activities the school collects money
    for (Tuition, Registration, Practical, Board Exams, etc.), each of
    which gets billed and invoiced separately.
    """
    template_name = 'finance/fee_type_list.html'
    context_object_name = 'fee_types'

    def get_queryset(self):
        return selectors.get_fee_type_list(
            include_archived=self.request.GET.get('archived') == '1',
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['show_archived'] = self.request.GET.get('archived') == '1'
        return context


class FeeTypeCreateView(FinanceManagementRoleMixin, CreateView):
    model = FeeType
    form_class = FeeTypeForm
    template_name = 'finance/fee_type_form.html'
    success_url = reverse_lazy('finance:fee_type_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['form_title'] = 'Add Fee Type'
        return context

    def form_valid(self, form):
        messages.success(self.request, f'Fee type "{form.instance}" created.')
        return super().form_valid(form)


class FeeTypeUpdateView(FinanceManagementRoleMixin, UpdateView):
    model = FeeType
    form_class = FeeTypeForm
    template_name = 'finance/fee_type_form.html'
    success_url = reverse_lazy('finance:fee_type_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['form_title'] = f'Edit {self.object}'
        return context

    def form_valid(self, form):
        messages.success(self.request, f'Fee type "{form.instance}" updated.')
        return super().form_valid(form)


class FeeTypeArchiveToggleView(FinanceManagementRoleMixin, View):
    def post(self, request, pk):
        fee_type = get_object_or_404(FeeType.all_objects, pk=pk)
        if fee_type.is_deleted:
            services.restore_fee_type(fee_type)
            messages.success(request, f'Fee type "{fee_type}" restored.')
        else:
            services.archive_fee_type(fee_type)
            messages.success(request, f'Fee type "{fee_type}" archived.')
        return redirect('finance:fee_type_list')


class FeeStructureListView(FinanceManagementRoleMixin, PaginatedListMixin, ListView):
    template_name = 'finance/fee_structure_list.html'
    context_object_name = 'fee_structures'

    def get_queryset(self):
        return selectors.get_fee_structure_list(
            session=self.request.GET.get('session'),
            department=self.request.GET.get('department'),
            level=self.request.GET.get('level'),
            fee_type=self.request.GET.get('fee_type'),
            programme=self.request.GET.get('programme'),
            include_archived=self.request.GET.get('archived') == '1',
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['sessions'] = get_active_sessions()
        context['departments'] = get_active_departments()
        context['programmes'] = academic_selectors.get_active_programmes()
        context['current_programme'] = self.request.GET.get('programme', '')
        context['fee_types'] = selectors.get_active_fee_types()
        context['level_choices'] = Level.choices
        context['current_session'] = self.request.GET.get('session', '')
        context['current_department'] = self.request.GET.get('department', '')
        context['current_level'] = self.request.GET.get('level', '')
        context['current_fee_type'] = self.request.GET.get('fee_type', '')
        context['show_archived'] = self.request.GET.get('archived') == '1'
        return context


def _report_generation(request, fee_structure):
    """Reports the outcome of services.generate_invoices_for_published_fee
    (publishing a fee bills its eligible students; nobody has to request
    an invoice).
    """
    result = services.generate_invoices_for_published_fee(fee_structure)
    if result is None:
        messages.info(request, 'Fee is unpublished: no invoices generated and students cannot see or pay it.')
        return
    created, skipped = result
    messages.success(
        request,
        f'{created} new invoice(s) generated for eligible students'
        + (f' ({skipped} already invoiced).' if skipped else '.'),
    )


class FeeStructureStudentsView(FinanceManagementRoleMixin, PaginatedListMixin, ListView):
    """Who a fee actually applies to, and where each of them stands."""
    template_name = 'finance/fee_structure_students.html'
    context_object_name = 'rows'

    def dispatch(self, request, *args, **kwargs):
        self.fee_structure = get_object_or_404(
            FeeStructure.all_objects.select_related('fee_type', 'department', 'programme', 'session', 'semester'),
            pk=kwargs['pk'],
        )
        return super().dispatch(request, *args, **kwargs)

    def get_queryset(self):
        students = selectors.get_eligible_students(self.fee_structure).select_related('user').order_by('matric_number')
        invoices = {
            invoice.student_id: invoice
            for invoice in Invoice.objects.filter(fee_structure=self.fee_structure)
        }
        return [{'student': student, 'invoice': invoices.get(student.pk)} for student in students]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['fee_structure'] = self.fee_structure
        return context


class FeeStructureCreateView(FinanceManagementRoleMixin, CreateView):
    model = FeeStructure
    form_class = FeeStructureForm
    template_name = 'finance/fee_structure_form.html'
    success_url = reverse_lazy('finance:fee_structure_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['form_title'] = 'Add Fee Structure'
        return context

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, f'Fee structure "{self.object}" created.')
        _report_generation(self.request, self.object)
        return response


class FeeStructureUpdateView(FinanceManagementRoleMixin, UpdateView):
    model = FeeStructure
    form_class = FeeStructureForm
    template_name = 'finance/fee_structure_form.html'
    success_url = reverse_lazy('finance:fee_structure_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['form_title'] = f'Edit {self.object}'
        return context

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, f'Fee structure "{self.object}" updated.')
        _report_generation(self.request, self.object)
        return response


class FeeStructureArchiveToggleView(FinanceManagementRoleMixin, View):
    def post(self, request, pk):
        fee_structure = get_object_or_404(FeeStructure.all_objects, pk=pk)
        if fee_structure.is_deleted:
            services.restore_fee_structure(fee_structure)
            messages.success(request, f'Fee structure "{fee_structure}" restored.')
        else:
            services.archive_fee_structure(fee_structure)
            messages.success(request, f'Fee structure "{fee_structure}" archived.')
        return redirect('finance:fee_structure_list')


class InvoiceListView(FinanceManagementRoleMixin, PaginatedListMixin, ListView):
    """FR-FIN-03 (partial): view all generated invoices and their status."""
    template_name = 'finance/invoice_list.html'
    context_object_name = 'invoices'

    def get_queryset(self):
        return selectors.get_invoice_list(
            session=self.request.GET.get('session'),
            department=self.request.GET.get('department'),
            level=self.request.GET.get('level'),
            status=self.request.GET.get('status'),
            fee_type=self.request.GET.get('fee_type'),
            programme=self.request.GET.get('programme'),
            search=self.request.GET.get('q'),
            include_archived=self.request.GET.get('archived') == '1',
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['sessions'] = get_active_sessions()
        context['departments'] = get_active_departments()
        context['programmes'] = academic_selectors.get_active_programmes()
        context['current_programme'] = self.request.GET.get('programme', '')
        context['current_q'] = self.request.GET.get('q', '')
        context['fee_types'] = selectors.get_active_fee_types()
        context['level_choices'] = Level.choices
        context['status_choices'] = Invoice.Status.choices
        context['current_session'] = self.request.GET.get('session', '')
        context['current_department'] = self.request.GET.get('department', '')
        context['current_level'] = self.request.GET.get('level', '')
        context['current_status'] = self.request.GET.get('status', '')
        context['current_fee_type'] = self.request.GET.get('fee_type', '')
        context['show_archived'] = self.request.GET.get('archived') == '1'
        return context


class BulkInvoiceGenerateView(FinanceManagementRoleMixin, FormView):
    """FR-FIN-02: bulk generation for a whole department/level."""
    form_class = BulkInvoiceGenerateForm
    template_name = 'finance/invoice_generate_bulk.html'
    success_url = reverse_lazy('finance:invoice_list')

    def form_valid(self, form):
        try:
            created_count, skipped_count = services.bulk_generate_invoices(
                fee_structure=form.cleaned_data['fee_structure'],
                due_date=form.cleaned_data['due_date'],
            )
        except ValidationError as exc:
            form.add_error(None, exc.message)
            return self.form_invalid(form)
        if created_count:
            messages.success(
                self.request,
                f'Generated {created_count} invoice(s). '
                f'{skipped_count} student(s) already had an invoice for this fee structure and were skipped.'
                if skipped_count else f'Generated {created_count} invoice(s).',
            )
        else:
            messages.warning(
                self.request,
                'No invoices were generated - there are no eligible students without one for this fee structure.',
            )
        return redirect(self.success_url)


class BulkInvoiceGenerateAllFeeTypesView(FinanceManagementRoleMixin, FormView):
    """Generates invoices for every fee type billed to a department/level/
    session in one action (Tuition, Registration, Practical, Board Exams,
    etc.), instead of the Bursar running the single-fee-type bulk
    generator once per activity every session.
    """
    form_class = BulkInvoiceGenerateAllFeeTypesForm
    template_name = 'finance/invoice_generate_bulk_all.html'
    success_url = reverse_lazy('finance:invoice_list')

    def form_valid(self, form):
        try:
            breakdown = services.bulk_generate_invoices_for_all_fee_types(
                department=form.cleaned_data['department'],
                level=form.cleaned_data['level'],
                session=form.cleaned_data['session'],
                due_date=form.cleaned_data['due_date'],
            )
        except ValidationError as exc:
            form.add_error(None, exc.message)
            return self.form_invalid(form)

        total_created = sum(row['created'] for row in breakdown)
        total_skipped = sum(row['skipped'] for row in breakdown)

        if total_created:
            parts = ', '.join(f"{row['fee_type']}: {row['created']}" for row in breakdown if row['created'])
            message = f'Generated {total_created} invoice(s) across {len(breakdown)} fee type(s) ({parts}).'
            if total_skipped:
                message += f' {total_skipped} already-billed invoice(s) skipped.'
            messages.success(self.request, message)
        else:
            messages.warning(
                self.request,
                'No invoices were generated - every matching active student already has an invoice '
                'for every fee type in this department, level, and session.',
            )
        return redirect(self.success_url)


class IndividualInvoiceGenerateView(FinanceManagementRoleMixin, FormView):
    """FR-FIN-02: individual generation for a single student."""
    form_class = IndividualInvoiceGenerateForm
    template_name = 'finance/invoice_generate_individual.html'
    success_url = reverse_lazy('finance:invoice_list')

    def form_valid(self, form):
        try:
            invoice = services.generate_invoice(
                student=form.cleaned_data['student'],
                fee_structure=form.cleaned_data['fee_structure'],
                due_date=form.cleaned_data['due_date'],
            )
        except ValidationError as exc:
            form.add_error(None, exc.message)
            return self.form_invalid(form)

        messages.success(self.request, f'Invoice generated for {invoice.student.matric_number}.')
        return redirect(self.success_url)


class MyInvoicesView(RoleRequiredMixin, ListView):
    """FR-FIN-04 (student-facing half): a student's own invoices. Read-only:
    invoices for every published fee that applies to the student's
    programme, level and current semester/session are issued when the
    event that creates the obligation happens (fee published, level
    semester opened, student admitted/moved - see finance.signals), so
    there is nothing to search for or request. Enforced here on the
    backend, not in the template.
    """
    allowed_roles = (Role.STUDENT,)
    template_name = 'finance/my_invoices.html'
    context_object_name = 'invoices'

    def get_queryset(self):
        student_profile = getattr(self.request.user, 'student_profile', None)
        if not student_profile:
            return Invoice.objects.none()
        return selectors.get_invoices_for_student(student_profile)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['student_profile'] = getattr(self.request.user, 'student_profile', None)
        return context


class PaymentListView(FinanceManagementRoleMixin, PaginatedListMixin, ListView):
    """FR-FIN-03: view all payments and their statuses."""
    template_name = 'finance/payment_list.html'
    context_object_name = 'payments'

    def get_queryset(self):
        qs = Payment.objects.select_related(
            'invoice', 'invoice__student', 'invoice__student__user', 'verified_by',
        )
        method = self.request.GET.get('method')
        status = self.request.GET.get('status')
        if method:
            qs = qs.filter(method=method)
        if status:
            qs = qs.filter(status=status)
        search = self.request.GET.get('q')
        if search:
            qs = qs.filter(
                Q(reference__icontains=search)
                | Q(invoice__invoice_number__icontains=search)
                | Q(invoice__student__matric_number__icontains=search)
            )
        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['current_q'] = self.request.GET.get('q', '')
        context['method_choices'] = Payment.Method.choices
        context['status_choices'] = Payment.Status.choices
        context['current_method'] = self.request.GET.get('method', '')
        context['current_status'] = self.request.GET.get('status', '')
        return context


class RecordOfflinePaymentView(RoleRequiredMixin, FormView):
    """Recording an offline (bank-teller) payment is Super Admin-only -
    unlike the rest of finance, it's deliberately kept out of the
    Bursar's hands since it lets someone credit an invoice without any
    Paystack verification trail.
    """
    allowed_roles = (Role.SUPER_ADMIN,)
    form_class = RecordOfflinePaymentForm
    template_name = 'finance/record_offline_payment.html'
    success_url = reverse_lazy('finance:invoice_list')

    def form_valid(self, form):
        try:
            payment = services.record_offline_payment(
                invoice=form.cleaned_data['invoice'],
                amount=form.cleaned_data['amount'],
                reference=form.cleaned_data['reference'],
                notes=form.cleaned_data['notes'],
                recorded_by=self.request.user,
            )
        except ValidationError as exc:
            form.add_error(None, exc.message)
            return self.form_invalid(form)

        messages.success(
            self.request,
            format_html(
                'Payment of {} recorded for {}. Invoice status: {}. '
                '<a href="{}" target="_blank" rel="noopener" class="alert-link">Print receipt</a>',
                payment.amount, payment.invoice.student.matric_number,
                payment.invoice.get_status_display(),
                reverse('finance:staff_payment_receipt', args=[payment.pk]),
            ),
        )
        return redirect(self.success_url)


class VerifyOnlinePaymentView(FinanceManagementRoleMixin, View):
    """FR-FIN-03: manual fallback to re-check a pending online payment
    against Paystack directly, in case the browser callback or webhook
    never fired.
    """
    def post(self, request, pk):
        payment = get_object_or_404(Payment, pk=pk, method=Payment.Method.ONLINE)
        try:
            services.verify_online_payment(payment.reference)
        except (ValidationError, paystack.PaystackError) as exc:
            messages.error(request, str(exc))
        else:
            payment.refresh_from_db()
            messages.success(request, f'Payment {payment.reference} is now {payment.get_status_display()}.')
        return redirect('finance:payment_list')


class InitiateOnlinePaymentView(RoleRequiredMixin, View):
    """Student confirms payment of ONE invoice, then is redirected to
    Paystack for exactly that invoice's outstanding balance - no other
    invoice, arrears or obligation is ever added to it. GET shows the
    confirmation; POST starts the checkout.
    """
    allowed_roles = (Role.STUDENT,)
    template_name = 'finance/initiate_payment.html'

    def get_invoice(self, request, pk):
        student_profile = getattr(request.user, 'student_profile', None)
        if not student_profile:
            return None
        return selectors.get_invoices_for_student(student_profile).filter(pk=pk).first()

    def get(self, request, pk):
        invoice = self.get_invoice(request, pk)
        if not invoice:
            messages.error(request, 'Invoice not found.')
            return redirect('finance:my_invoices')
        if invoice.balance <= 0:
            messages.info(request, 'This invoice has no outstanding balance.')
            return redirect('finance:my_invoices')
        return render(request, self.template_name, {'invoice': invoice})

    def post(self, request, pk):
        invoice = self.get_invoice(request, pk)
        if not invoice:
            messages.error(request, 'Invoice not found.')
            return redirect('finance:my_invoices')

        callback_url = request.build_absolute_uri(reverse('finance:payment_callback'))
        try:
            authorization_url = services.initiate_online_payment(
                invoice=invoice,
                email=request.user.email,
                callback_url=callback_url,
            )
        except (ValidationError, paystack.PaystackError) as exc:
            messages.error(request, ' '.join(exc.messages) if isinstance(exc, ValidationError) else str(exc))
            return redirect('finance:my_invoices')

        return redirect(authorization_url)


def _render_receipt(request, payment):
    """The printable receipt PDF for one successful payment, whoever asks."""
    from django.conf import settings

    from apps.core.utils.pdf import render_to_pdf_response, static_image_data_uri
    from apps.core.utils.formatters import amount_in_words

    totals = selectors.get_receipt_totals(payment)
    context = {
        'payment': payment,
        'invoice': payment.invoice,
        'student': payment.invoice.student,
        'fee_structure': payment.invoice.fee_structure,
        'receipt_number': payment.receipt_number,
        'logo': static_image_data_uri('img/brand/logo1.png'),
        'college_name': settings.COLLEGE_NAME,
        'amount_words': amount_in_words(payment.amount),
        'paid_to_date': totals['paid_to_date'],
        'balance': totals['balance'],
        'is_fully_paid': totals['balance'] <= 0,
        'received_by': (
            payment.verified_by.get_full_name() or payment.verified_by.username
            if payment.verified_by_id else 'Paystack (online payment)'
        ),
    }
    return render_to_pdf_response(
        'finance/payment_receipt_pdf.html', context,
        filename=f'{payment.receipt_number}.pdf', inline=request.GET.get('download') != '1',
    )


class PaymentReceiptView(RoleRequiredMixin, View):
    """The student's printable payment receipt (PDF) for one successful
    payment - opens in the browser, ready to print or save. Only the
    student's own successful payments have a receipt (offline bank-teller
    payments included)."""
    allowed_roles = (Role.STUDENT,)

    def get(self, request, pk):
        student_profile = getattr(request.user, 'student_profile', None)
        payment = selectors.get_receipt_payment_for_student(student_profile, pk) if student_profile else None
        if payment is None:
            messages.error(request, 'Receipt not found - a receipt is only issued for a successful payment of yours.')
            return redirect('finance:my_invoices')
        return _render_receipt(request, payment)


class StaffPaymentReceiptView(FinanceManagementRoleMixin, View):
    """Bursar / Super Admin print the receipt for any successful payment -
    in particular an offline (bank-teller) payment they have just recorded,
    to hand to the student."""

    def get(self, request, pk):
        payment = selectors.get_receipt_payment_for_student(None, pk)
        if payment is None:
            messages.error(request, 'Receipt not found - a receipt is only issued for a successful payment.')
            return redirect('finance:payment_list')
        return _render_receipt(request, payment)


class PaymentCallbackView(LoginRequiredMixin, View):
    """Paystack redirects the payer's browser here after checkout."""

    def get(self, request):
        reference = request.GET.get('reference')
        if not reference:
            messages.error(request, 'Missing payment reference.')
            return redirect('finance:my_invoices')

        try:
            payment = services.verify_online_payment(reference)
        except (ValidationError, paystack.PaystackError) as exc:
            messages.error(request, str(exc))
            return redirect('finance:my_invoices')

        if payment.status == Payment.Status.SUCCESSFUL:
            messages.success(
                request,
                f'Payment successful! Invoice status: {payment.invoice.get_status_display()}. '
                'Your receipt is ready - use the Receipt button next to the invoice.',
            )
        else:
            messages.error(request, 'Payment was not successful. Please try again.')
        return redirect('finance:my_invoices')


@method_decorator(csrf_exempt, name='dispatch')
class PaystackWebhookView(View):
    """Server-to-server notification from Paystack - the reliable path,
    independent of whether the payer's browser makes it back to the
    callback view. No login/CSRF: this is Paystack's server calling us,
    not a browser session.
    """

    def post(self, request):
        if not paystack.verify_webhook_signature(request):
            logger.warning('Rejected Paystack webhook with invalid signature')
            return HttpResponseBadRequest('Invalid signature')

        event = json.loads(request.body)

        if event.get('event') == 'charge.success':
            reference = event['data']['reference']
            try:
                services.verify_online_payment(reference)
            except (ValidationError, paystack.PaystackError):
                logger.exception('Failed to process Paystack webhook for reference %s', reference)

        return HttpResponse(status=200)


class DefaulterListView(FinanceManagementRoleMixin, PaginatedListMixin, ListView):
    """FR-FIN-05: students with an outstanding balance past their due date."""
    template_name = 'finance/defaulter_list.html'
    context_object_name = 'defaulters'

    def get_queryset(self):
        return selectors.get_defaulters(
            session=self.request.GET.get('session'),
            department=self.request.GET.get('department'),
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['sessions'] = get_active_sessions()
        context['departments'] = get_active_departments()
        context['current_session'] = self.request.GET.get('session', '')
        context['current_department'] = self.request.GET.get('department', '')
        return context


class DefaulterExportView(FinanceManagementRoleMixin, View):
    """FR-FIN-05: export the same defaulter list as CSV."""

    def get(self, request):
        defaulters = selectors.get_defaulters(
            session=request.GET.get('session'),
            department=request.GET.get('department'),
        )

        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="defaulters.csv"'

        writer = csv.writer(response)
        writer.writerow(['Matric Number', 'Name', 'Department', 'Fee Structure', 'Amount Due', 'Amount Paid', 'Balance', 'Due Date'])
        for invoice in defaulters:
            writer.writerow([
                invoice.student.matric_number,
                invoice.student.user.get_full_name(),
                invoice.student.department.code,
                str(invoice.fee_structure),
                invoice.amount_due,
                invoice.amount_paid,
                invoice.balance,
                invoice.due_date,
            ])
        return response


class ProgrammeInvoiceReportView(FinanceManagementRoleMixin, View):
    """Invoice generation and payment performance per programme."""
    template_name = 'finance/programme_report.html'

    def get(self, request):
        session = request.GET.get('session') or None
        return render(request, self.template_name, {
            'report': selectors.get_programme_invoice_report(session=session),
            'sessions': get_active_sessions(),
            'current_session': request.GET.get('session', ''),
        })
