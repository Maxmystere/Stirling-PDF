package stirling.software.proprietary.service;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.util.List;
import java.util.Set;

import org.apache.pdfbox.Loader;
import org.apache.pdfbox.pdmodel.PDDocument;
import org.apache.pdfbox.pdmodel.PDPage;
import org.apache.pdfbox.pdmodel.PDPageContentStream;
import org.apache.pdfbox.pdmodel.common.PDRectangle;
import org.apache.pdfbox.pdmodel.font.PDType1Font;
import org.apache.pdfbox.pdmodel.font.Standard14Fonts;
import org.apache.pdfbox.pdmodel.interactive.annotation.PDAnnotationWidget;
import org.apache.pdfbox.pdmodel.interactive.form.PDAcroForm;
import org.apache.pdfbox.pdmodel.interactive.form.PDTextField;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.web.multipart.MultipartFile;
import org.springframework.web.server.ResponseStatusException;

import stirling.software.common.service.CustomPDFDocumentFactory;
import stirling.software.proprietary.model.api.ai.comments.TextChunk;

import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.json.JsonMapper;

@ExtendWith(MockitoExtension.class)
class FormFillAgentServiceTest {

    @Mock private AiEngineClient aiEngineClient;
    @Mock private CustomPDFDocumentFactory pdfDocumentFactory;

    private final ObjectMapper objectMapper = JsonMapper.builder().build();
    private FormFillAgentService service;

    @BeforeEach
    void setUp() {
        service =
                new FormFillAgentService(
                        aiEngineClient,
                        new PdfTextChunkExtractor(),
                        pdfDocumentFactory,
                        objectMapper,
                        null);
    }

    @Test
    void describePrefersTheCaptionAboveThenTheClosestLinesOnTheRow() {
        PDRectangle field = new PDRectangle(200, 600, 150, 20);
        List<TextChunk> chunks =
                List.of(
                        chunk("Applicant details", 200, 628, 120),
                        chunk("Full name:", 120, 604, 60),
                        chunk("(as on passport)", 380, 604, 90),
                        chunk("Far away note", 520, 604, 60),
                        chunk("Unrelated heading", 200, 700, 120));

        assertEquals(
                "Applicant details | Full name: | (as on passport)",
                FormFillAgentService.describe(field, chunks));
    }

    @Test
    void describeReturnsEmptyWhenNothingIsNearby() {
        PDRectangle field = new PDRectangle(200, 300, 150, 20);
        assertEquals(
                "", FormFillAgentService.describe(field, List.of(chunk("Footer", 200, 40, 60))));
    }

    @Test
    void describeCapsItsLength() {
        PDRectangle field = new PDRectangle(200, 600, 150, 20);
        String longLine = "x".repeat(FormFillAgentService.MAX_NEARBY_CHARS + 50);
        String text = FormFillAgentService.describe(field, List.of(chunk(longLine, 40, 604, 150)));
        assertEquals(FormFillAgentService.MAX_NEARBY_CHARS, text.length());
    }

    @Test
    void proposeAddsNearbyTextFromThePdfAndForwardsToTheEngine() throws IOException {
        byte[] pdf = formPdf();
        when(pdfDocumentFactory.load(any(MultipartFile.class), eq(true)))
                .thenAnswer(inv -> Loader.loadPDF(pdf));
        when(aiEngineClient.postLongRunning(
                        eq(FormFillAgentService.FILL_PATH), any(String.class), isNull()))
                .thenReturn("{\"filled\":[]}");

        String response =
                service.propose(
                        upload(pdf),
                        """
                        {"instructions": "Name Jane Doe", "fields": [
                          {"name": "text_1", "type": "text"},
                          {"name": "email", "type": "text", "nearbyText": "kept as sent"},
                          {"name": "not_in_pdf", "type": "text"}
                        ]}
                        """);

        assertEquals("{\"filled\":[]}", response);
        ArgumentCaptor<String> body = ArgumentCaptor.forClass(String.class);
        verify(aiEngineClient)
                .postLongRunning(eq(FormFillAgentService.FILL_PATH), body.capture(), isNull());
        JsonNode fields = objectMapper.readTree(body.getValue()).get("fields");
        assertTrue(fields.get(0).get("nearbyText").asString().contains("Full name:"));
        assertEquals("kept as sent", fields.get(1).get("nearbyText").asString());
        assertFalse(fields.get(2).has("nearbyText"));
        assertEquals(
                "Name Jane Doe",
                objectMapper.readTree(body.getValue()).get("instructions").asString());
    }

    @Test
    void nearbyTextReadsTheCaptionAboveADetectedField() throws IOException {
        try (PDDocument document = Loader.loadPDF(formPdf())) {
            String text = service.nearbyTextByField(document, Set.of("email")).get("email");
            assertTrue(text.contains("Email address"), text);
        }
    }

    @Test
    void malformedRequestIsA400AndNeverReachesTheEngine() {
        MockMultipartFile file = upload(new byte[] {0x25, 0x50, 0x44, 0x46}); // "%PDF"
        for (String bad : List.of("not json", "[]", "{\"fields\": {}}")) {
            ResponseStatusException ex =
                    assertThrows(ResponseStatusException.class, () -> service.propose(file, bad));
            assertEquals(HttpStatus.BAD_REQUEST, ex.getStatusCode());
        }
        verifyNoInteractions(aiEngineClient, pdfDocumentFactory);
    }

    private static TextChunk chunk(String text, float x, float y, float width) {
        return new TextChunk("c", 0, x, y, width, 12f, text);
    }

    private static MockMultipartFile upload(byte[] bytes) {
        return new MockMultipartFile(
                "fileInput", "form.pdf", MediaType.APPLICATION_PDF_VALUE, bytes);
    }

    /** One page: "Full name:" left of text_1, and "Email address" printed above email. */
    private static byte[] formPdf() throws IOException {
        try (PDDocument doc = new PDDocument()) {
            PDPage page = new PDPage(PDRectangle.A4);
            doc.addPage(page);
            try (PDPageContentStream cs = new PDPageContentStream(doc, page)) {
                cs.setFont(new PDType1Font(Standard14Fonts.FontName.HELVETICA), 12);
                cs.beginText();
                cs.newLineAtOffset(72, 695);
                cs.showText("Full name:");
                cs.endText();
                cs.beginText();
                cs.newLineAtOffset(200, 625);
                cs.showText("Email address");
                cs.endText();
            }
            PDAcroForm form = new PDAcroForm(doc);
            doc.getDocumentCatalog().setAcroForm(form);
            addTextField(form, page, "text_1", new PDRectangle(200, 690, 150, 20));
            addTextField(form, page, "email", new PDRectangle(200, 600, 150, 18));
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            doc.save(out);
            return out.toByteArray();
        }
    }

    private static void addTextField(PDAcroForm form, PDPage page, String name, PDRectangle rect)
            throws IOException {
        PDTextField field = new PDTextField(form);
        field.setPartialName(name);
        PDAnnotationWidget widget = field.getWidgets().getFirst();
        widget.setRectangle(rect);
        widget.setPage(page);
        page.getAnnotations().add(widget);
        form.getFields().add(field);
    }
}
