package stirling.software.proprietary.controller.api;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.multipart;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.multipart.MultipartFile;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.servlet.mvc.annotation.ResponseStatusExceptionResolver;
import org.springframework.web.servlet.mvc.support.DefaultHandlerExceptionResolver;

import stirling.software.proprietary.service.AiFeatureGate;
import stirling.software.proprietary.service.FormFillAgentService;

@ExtendWith(MockitoExtension.class)
class FormFillAgentControllerTest {

    @Mock private FormFillAgentService formFillAgentService;
    @Mock private AiFeatureGate aiFeatureGate;

    private MockMvc mockMvc;

    private final MockMultipartFile pdf =
            new MockMultipartFile(
                    "fileInput",
                    "form.pdf",
                    MediaType.APPLICATION_PDF_VALUE,
                    "%PDF-1.4\n%%EOF".getBytes());

    @BeforeEach
    void setUp() {
        mockMvc =
                MockMvcBuilders.standaloneSetup(
                                new FormFillAgentController(formFillAgentService, aiFeatureGate))
                        .setHandlerExceptionResolvers(
                                new ResponseStatusExceptionResolver(),
                                new DefaultHandlerExceptionResolver())
                        .build();
    }

    @Test
    void returnsTheEngineProposalAsJson() throws Exception {
        when(formFillAgentService.propose(any(MultipartFile.class), anyString()))
                .thenReturn("{\"filled\":[{\"fieldName\":\"text_1\",\"value\":\"Jane\"}]}");

        mockMvc.perform(multipart("/api/v1/ai/tools/form-fill").file(pdf).param("request", "{}"))
                .andExpect(status().isOk())
                .andExpect(content().contentType(MediaType.APPLICATION_JSON))
                .andExpect(
                        content()
                                .json(
                                        "{\"filled\":[{\"fieldName\":\"text_1\",\"value\":\"Jane\"}]}"));
    }

    @Test
    void featureSwitchOffIsA503AndSkipsTheEngine() throws Exception {
        doThrow(new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "off"))
                .when(aiFeatureGate)
                .requireFormFill();

        mockMvc.perform(multipart("/api/v1/ai/tools/form-fill").file(pdf).param("request", "{}"))
                .andExpect(status().isServiceUnavailable());
        verifyNoInteractions(formFillAgentService);
    }

    @Test
    void missingRequestIsA400() throws Exception {
        mockMvc.perform(multipart("/api/v1/ai/tools/form-fill").file(pdf))
                .andExpect(status().isBadRequest());
        verifyNoInteractions(formFillAgentService);
    }
}
