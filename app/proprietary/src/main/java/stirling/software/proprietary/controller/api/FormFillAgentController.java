package stirling.software.proprietary.controller.api;

import java.io.IOException;

import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;

import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.tags.Tag;

import lombok.RequiredArgsConstructor;

import stirling.software.proprietary.service.AiFeatureGate;
import stirling.software.proprietary.service.AiToolInputValidator;
import stirling.software.proprietary.service.FormFillAgentService;

@RestController
@RequestMapping("/api/v1/ai/tools")
@RequiredArgsConstructor
@Tag(name = "AI Tools", description = "Dispatchable AI-backed tools.")
public class FormFillAgentController {

    private final FormFillAgentService formFillAgentService;
    private final AiFeatureGate aiFeatureGate;

    @PostMapping(
            value = "/form-fill",
            consumes = MediaType.MULTIPART_FORM_DATA_VALUE,
            produces = MediaType.APPLICATION_JSON_VALUE)
    @Operation(
            summary = "Propose form field values from typed instructions",
            description =
                    """
                    Returns the values the AI proposes for the listed fields, the proposals it
                    rejected (unknown field, value not among the field's choices, too long) and
                    the details it could not place. The PDF is only read, never modified: the
                    caller applies the values to its own draft and saves through the usual form
                    fill endpoint.
                    """)
    public ResponseEntity<String> proposeValues(
            @Parameter(description = "The PDF whose fields are being filled", required = true)
                    @RequestParam("fileInput")
                    MultipartFile fileInput,
            @Parameter(
                            description =
                                    "JSON: {instructions, fields[]} in the AI engine's"
                                            + " FormFillRequest shape",
                            required = true)
                    @RequestParam("request")
                    String request)
            throws IOException {
        aiFeatureGate.requireFormFill();
        AiToolInputValidator.validatePdfUpload(fileInput);
        return ResponseEntity.ok()
                .contentType(MediaType.APPLICATION_JSON)
                .body(formFillAgentService.propose(fileInput, request));
    }
}
