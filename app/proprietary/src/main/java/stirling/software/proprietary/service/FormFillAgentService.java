package stirling.software.proprietary.service;

import java.io.IOException;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

import org.apache.pdfbox.pdmodel.PDDocument;
import org.apache.pdfbox.pdmodel.PDPage;
import org.apache.pdfbox.pdmodel.common.PDRectangle;
import org.apache.pdfbox.pdmodel.interactive.annotation.PDAnnotation;
import org.apache.pdfbox.pdmodel.interactive.annotation.PDAnnotationWidget;
import org.apache.pdfbox.pdmodel.interactive.form.PDAcroForm;
import org.apache.pdfbox.pdmodel.interactive.form.PDField;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.multipart.MultipartFile;
import org.springframework.web.server.ResponseStatusException;

import lombok.extern.slf4j.Slf4j;

import stirling.software.common.service.CustomPDFDocumentFactory;
import stirling.software.common.service.UserServiceInterface;
import stirling.software.proprietary.model.api.ai.comments.TextChunk;

import tools.jackson.core.JacksonException;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.node.ObjectNode;

/**
 * Asks the engine to propose form field values from the user's instructions. Read-only on the PDF:
 * the document is opened only to read the text printed around each field, which is often the only
 * description a field has (Auto Form Detection creates fields with generated names and no label).
 * The engine's JSON is returned untouched; the caller applies it to an unsaved draft.
 */
@Slf4j
@Service
public class FormFillAgentService {

    static final String FILL_PATH = "/api/v1/form/ai/fill";

    /** Under the engine's 500-character cap: every field's text lands in one prompt. */
    static final int MAX_NEARBY_CHARS = 300;

    /** How far left or right of a field a same-row line may sit and still describe it, in pt. */
    static final float ROW_REACH = 250f;

    /** How far above a field a caption line may sit, in pt. */
    static final float ABOVE_REACH = 28f;

    private static final int MAX_ROW_LINES = 2;

    private final AiEngineClient aiEngineClient;
    private final PdfTextChunkExtractor pdfTextChunkExtractor;
    private final CustomPDFDocumentFactory pdfDocumentFactory;
    private final ObjectMapper objectMapper;
    private final UserServiceInterface userService;

    public FormFillAgentService(
            AiEngineClient aiEngineClient,
            PdfTextChunkExtractor pdfTextChunkExtractor,
            CustomPDFDocumentFactory pdfDocumentFactory,
            ObjectMapper objectMapper,
            @Autowired(required = false) UserServiceInterface userService) {
        this.aiEngineClient = aiEngineClient;
        this.pdfTextChunkExtractor = pdfTextChunkExtractor;
        this.pdfDocumentFactory = pdfDocumentFactory;
        this.objectMapper = objectMapper;
        this.userService = userService;
    }

    /**
     * Forward a fill request to the engine, adding each field's {@code nearbyText} unless the
     * caller already set one.
     *
     * @param requestJson the engine's {@code FormFillRequest} shape; validated by the engine
     * @return the engine's {@code FormFillResponse} JSON
     * @throws ResponseStatusException 400 when {@code requestJson} is not an object with a {@code
     *     fields} array; engine failures as mapped by {@link AiEngineClient}
     */
    public String propose(MultipartFile pdf, String requestJson) throws IOException {
        ObjectNode request = parseRequest(requestJson);
        List<ObjectNode> fields = new ArrayList<>();
        for (JsonNode field : request.get("fields")) {
            if (field instanceof ObjectNode object && object.path("name").isTextual()) {
                fields.add(object);
            }
        }

        try (PDDocument document = pdfDocumentFactory.load(pdf, true)) {
            Set<String> names =
                    fields.stream()
                            .map(f -> f.get("name").asString())
                            .collect(Collectors.toCollection(LinkedHashSet::new));
            Map<String, String> nearby = nearbyTextByField(document, names);
            for (ObjectNode field : fields) {
                String text = nearby.get(field.get("name").asString());
                if (text != null && !field.path("nearbyText").isTextual()) {
                    field.put("nearbyText", text);
                }
            }
            log.info("[form-fill] fields={} withNearbyText={}", fields.size(), nearby.size());
        }

        return aiEngineClient.postLongRunning(
                FILL_PATH, objectMapper.writeValueAsString(request), currentUserId());
    }

    private ObjectNode parseRequest(String requestJson) {
        try {
            if (objectMapper.readTree(requestJson) instanceof ObjectNode object
                    && object.path("fields").isArray()) {
                return object;
            }
        } catch (JacksonException e) {
            log.debug("[form-fill] unparseable request: {}", e.getOriginalMessage());
        }
        throw new ResponseStatusException(
                HttpStatus.BAD_REQUEST, "request must be a JSON object with a fields array");
    }

    Map<String, String> nearbyTextByField(PDDocument document, Set<String> names)
            throws IOException {
        PDAcroForm form = document.getDocumentCatalog().getAcroForm();
        if (form == null || names.isEmpty()) {
            return Map.of();
        }
        Map<Integer, List<TextChunk>> chunksByPage =
                pdfTextChunkExtractor.extract(document).stream()
                        .collect(Collectors.groupingBy(TextChunk::page));

        Map<String, String> result = new HashMap<>();
        for (String name : names) {
            PDField field = form.getField(name);
            if (field == null || field.getWidgets().isEmpty()) {
                continue;
            }
            PDAnnotationWidget widget = field.getWidgets().getFirst();
            int pageIndex = pageIndexOf(document, widget);
            // Chunk boxes are in the rotated display frame, widget rects are not; on a rotated
            // page they would be compared in different spaces, so no text beats wrong text.
            if (pageIndex < 0 || document.getPage(pageIndex).getRotation() != 0) {
                continue;
            }
            String text =
                    describe(
                            widget.getRectangle(), chunksByPage.getOrDefault(pageIndex, List.of()));
            if (!text.isEmpty()) {
                result.put(name, text);
            }
        }
        return result;
    }

    /**
     * Text a reader would take as the field's caption: the nearest line directly above it, then up
     * to two lines on its own row, closest first. Lines are in PDF user space like {@code rect}.
     */
    static String describe(PDRectangle rect, List<TextChunk> pageChunks) {
        float left = rect.getLowerLeftX();
        float right = rect.getUpperRightX();
        float bottom = rect.getLowerLeftY();
        float top = rect.getUpperRightY();

        List<String> parts = new ArrayList<>();
        pageChunks.stream()
                .filter(c -> c.y() >= top - 2f && c.y() <= top + ABOVE_REACH)
                .filter(c -> c.x() < right + 20f && c.x() + c.width() > left - 20f)
                .min(Comparator.comparingDouble(TextChunk::y))
                .ifPresent(c -> parts.add(c.text()));
        pageChunks.stream()
                .filter(c -> c.y() < top && c.y() + c.height() > bottom)
                .filter(c -> horizontalGap(c, left, right) <= ROW_REACH)
                .sorted(Comparator.comparingDouble(c -> horizontalGap(c, left, right)))
                .limit(MAX_ROW_LINES)
                .map(TextChunk::text)
                .filter(text -> !parts.contains(text))
                .forEach(parts::add);

        String joined = String.join(" | ", parts).strip();
        return joined.length() > MAX_NEARBY_CHARS ? joined.substring(0, MAX_NEARBY_CHARS) : joined;
    }

    private static float horizontalGap(TextChunk chunk, float left, float right) {
        return Math.max(0f, Math.max(chunk.x() - right, left - (chunk.x() + chunk.width())));
    }

    private static int pageIndexOf(PDDocument document, PDAnnotationWidget widget)
            throws IOException {
        PDPage page = widget.getPage();
        if (page != null) {
            int index = document.getPages().indexOf(page);
            if (index >= 0) {
                return index;
            }
        }
        for (int i = 0; i < document.getNumberOfPages(); i++) {
            for (PDAnnotation annotation : document.getPage(i).getAnnotations()) {
                if (annotation.getCOSObject() == widget.getCOSObject()) {
                    return i;
                }
            }
        }
        return -1;
    }

    private String currentUserId() {
        return userService != null ? userService.getCurrentUsername() : null;
    }
}
